"""Managed workbooks pinned to one immutable M3 revision."""

from collections import OrderedDict
from collections.abc import Mapping
from contextlib import suppress
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal, localcontext
from types import MappingProxyType
import time
import uuid
import weakref

from ._pages import pages
from ._protocol import (
    ASheetError,
    CommitUnknown,
    InvalidValue,
    LimitExceeded,
    NoChanges,
    NotFound,
    Preview,
    PreviewExpired,
    ProtocolError,
    ReadOnly,
    Receipt,
    VersionConflict,
    check,
    decode,
    encode,
    identifier,
    number,
    string,
)
from ._session import LocalSession


def open(name):
    return Book(identifier(name), LocalSession())


def _revision(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise InvalidValue("Expected a positive revision")
    return value


class Book:
    def __init__(self, name, session):
        self._name = name
        self._session = session
        self._release = weakref.finalize(self, session.close)
        self._epoch = 0
        self._draft = {}
        self._cache = OrderedDict()
        self._active = {}
        self._unknown = None
        self.last_request_id = None
        try:
            self.refresh()
        except BaseException:
            self._release()
            raise

    def _guard(self, write=False):
        if not self._release.alive:
            raise ASheetError("Workbook closed", code="CLOSED")
        if write and self._unknown:
            raise CommitUnknown("Writes suspended", request_id=self._unknown)

    def __enter__(self):
        self._guard()
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self._release.alive:
            try:
                self._reset()
            finally:
                self._release()

    def _call(self, op, *, reason="script", **params):
        self._guard()
        return self._session.request(
            dict(op=op, book=self._name, **params), reason=reason
        )

    def _reset(self):
        self._epoch += 1
        self._draft.clear()
        self._cache.clear()
        self._discard()

    def _discard(self, draft_only=False, abandoned_only=False):
        # Identical trials can share an M3 token, even across preview modes.
        removed = set()
        for idx, (ref, token, staged) in list(self._active.items()):
            if (not abandoned_only or ref() is None) and (staged or not draft_only):
                removed.add(token)
                del self._active[idx]
        if not self._unknown:
            for token in removed.difference(
                token for _, token, _ in self._active.values()
            ):
                with suppress(ASheetError):
                    self._call("cancel", reason="cleanup", previewId=token)

    def refresh(self, *, discard=False):
        self._guard()
        if self._draft and discard is not True:
            raise ASheetError("Pending draft", code="PENDING_CHANGES")
        rev = self._call("head")["revision"]
        meta = self._call("describe", revision=rev)
        check(
            isinstance(meta.get("fields"), list)
            and isinstance(meta.get("summaries"), dict)
        )
        fields = {}
        for f in meta["fields"]:
            check(
                isinstance(f, dict)
                and isinstance(f.get("name"), str)
                and ("type" in f or "formula" in f)
                and type(f.get("writable")) is bool
            )
            fields[f["name"]] = f
        primary = meta.get("primaryKey")
        check(
            primary in fields and fields[primary].get("type") == "string",
            "String primary key required",
        )
        meta["summaries"] = {k: number(v) for k, v in meta["summaries"].items()}
        self._reset()
        self._rev, self._meta, self._fields, self._primary = rev, meta, fields, primary
        return rev

    def info(self):
        self._guard()
        if "summary_formulas" not in self._meta:
            formulas = {}
            for name in self._meta["summaries"]:
                detail = self.explain(summary=name).get("explanation")
                check(
                    isinstance(detail, dict) and isinstance(detail.get("formula"), str)
                )
                formulas[name] = detail["formula"]
            self._meta["summary_formulas"] = formulas
        return dict(deepcopy(self._meta), name=self._name)

    def _field(self, name, writing=False):
        string(name)
        if writing and (name in self._meta["summaries"] or name == self._primary):
            raise ReadOnly(name)
        field = self._fields.get(name)
        if field is None:
            raise InvalidValue(f"Unknown field: {name}")
        if writing and not field["writable"]:
            raise ReadOnly(name)
        return field

    def _projection(self, fields):
        if fields is None:
            return list(self._fields)
        if isinstance(fields, str):
            raise InvalidValue("Expected a sequence of field names")
        return list(dict.fromkeys(self._field(f)["name"] for f in fields))

    def _row(self, raw, fields):
        check(set(raw) == set(fields) | {self._primary})
        row = {k: decode(self._fields[k], v) for k, v in raw.items()}
        key = row[self._primary]
        check(isinstance(key, str))
        self._cache.setdefault(key, {}).update(row)
        # Keep scans streaming while retaining a full batch of recent expects.
        self._cache.move_to_end(key)
        if len(self._cache) > 1000:
            self._cache.popitem(last=False)
        return row

    def _read(self, key, fields, reason):
        query = dict(revision=self._rev, key=string(key), fields=fields)
        page = next(pages(self._call, "read", query, ["rows"], reason))
        check(page["total"] == 1 and page["rows"][0].get(self._primary) == key)
        return self._row(page["rows"][0], fields)

    def get(self, key, fields=None):
        self._guard()
        return self._read(key, self._projection(fields), "script")

    def get_many(self, keys, fields=None):
        self._guard()
        projection = self._projection(fields)
        found = {}
        rows = []
        for key in keys:
            if string(key) not in found:
                try:
                    found[key] = self._read(key, projection, "get_many")
                except NotFound:
                    found[key] = None
            rows.append(None if found[key] is None else found[key].copy())
        return rows

    def _iterate(self, epoch, op, group, query):
        def validate():
            self._guard()
            if self._epoch != epoch:
                raise VersionConflict("Iterator invalidated")

        validate()
        for page in pages(self._call, op, query, [group]):
            if op == "find" and not query["filter"]:
                check(page["total"] == self._meta.get("records"))
            for item in page[group]:
                yield self._row(item, query["fields"]) if op == "find" else item
                validate()

    def find(self, *, fields=None, where=None, **eq):
        self._guard()
        if where is None:
            where = {}
        if not isinstance(where, Mapping) or eq.keys() & where.keys():
            raise InvalidValue("Invalid or duplicate conditions")
        filters = {
            k: string(v) if k == self._primary else encode(self._field(k), v)
            for k, v in {**where, **eq}.items()
        }
        query = dict(
            revision=self._rev, fields=self._projection(fields), filter=filters
        )
        return self._iterate(self._epoch, "find", "rows", query)

    def scan(self, fields=None):
        return self.find(fields=fields)

    def distinct(self, field, *, limit=32):
        """All values in first-seen order. Raise LimitExceeded if incomplete."""
        return self._discover("distinct", [field], limit)

    def profile(self, fields, *, limit=32):
        """Bounded per-column values and completeness at this book's revision."""
        return self._discover("profile", fields, limit)

    def _discover(self, op, fields, limit):
        self._guard()
        if (
            type(limit) is not int
            or not isinstance(fields, (list, tuple))
            or not fields
        ):
            raise InvalidValue("Expected a field list and an integer limit")
        if len(fields) > 32 or not 1 <= limit <= 256:
            raise LimitExceeded()
        names = self._projection(fields)
        if len(names) != len(fields):
            raise InvalidValue("Duplicate fields")
        exact = op == "distinct"
        params = dict(field=names[0]) if exact else dict(fields=names)
        data = self._call(op, revision=self._rev, limit=limit, **params)
        records = data.get("records")
        check(type(records) is int and records == self._meta["records"])
        columns = {names[0]: data} if exact else data.get("fields")
        check(isinstance(columns, dict) and set(columns) == set(names))
        result = {}
        for name, column in columns.items():
            check(isinstance(column, dict))
            raw = column.get("values")
            complete = True if exact else column.get("complete")
            check(
                type(complete) is bool
                and isinstance(raw, list)
                and bool(raw) == bool(records)
                and len(raw) <= min(records, limit)
                and (complete or len(raw) == limit < records)
            )
            values = [decode(self._fields[name], v) for v in raw]
            check(len(set(values)) == len(values))
            if exact:
                return values
            result[name] = dict(values=values, complete=complete)
        return dict(revision=self._rev, records=records, fields=result)

    def history(self, *, revision=None):
        self._guard()
        top = self._rev if revision is None else _revision(revision)
        return self._iterate(self._epoch, "history", "entries", dict(revision=top))

    def _edit(self, draft, key, values):
        string(key)
        if not isinstance(values, Mapping) or not values:
            raise InvalidValue("Expected one or more field values")
        encoded = {k: encode(self._field(k, True), v) for k, v in values.items()}
        missing = [
            k
            for k in values
            if (key, k) not in draft and k not in self._cache.get(key, {})
        ]
        if missing:
            self._read(key, missing, "expect")
        for field, value in encoded.items():
            if (key, field) in draft:
                original = draft[key, field]["expect"]
            else:
                original = encode(self._fields[field], self._cache[key][field])
            if original == value:
                draft.pop((key, field), None)
            else:
                draft[key, field] = dict(
                    key=key, field=field, expect=original, set=value
                )

    def set(self, key, **values):
        self._guard(write=True)
        draft = self._draft.copy()
        self._edit(draft, key, values)
        if draft != self._draft:
            self._discard(draft_only=True)
            self._draft = draft

    def preview(self, changes=None):
        self._guard(write=True)
        draft = self._draft
        if changes is not None:
            if not isinstance(changes, Mapping):
                raise InvalidValue("Expected a mapping of changes")
            draft = {}
            for key, values in changes.items():
                self._edit(draft, key, values)
                if len(draft) > 1000:
                    raise LimitExceeded()
        if not draft:
            raise NoChanges()
        if len(draft) > 1000:
            raise LimitExceeded()
        return self._trial("preview", changes is None, changes=list(draft.values()))

    def revert(self, revision):
        self._guard(write=True)
        return self._trial("revert", False, targetRevision=_revision(revision))

    def _trial(self, op, staged, **query):
        self._discard(abandoned_only=True)
        direct, derived = [], []
        token = None
        try:
            for page in pages(
                self._call,
                op,
                dict(query, baseRevision=self._rev),
                ["direct", "derived"],
            ):
                if token is None:
                    token, expires, counts = (
                        page.get("previewId"),
                        page.get("expiresAt"),
                        page.get("counts"),
                    )
                    check(
                        isinstance(token, str)
                        and token
                        and type(expires) is int
                        and isinstance(counts, dict)
                    )
                check(
                    page["revision"] == page.get("baseRevision") == self._rev
                    and page.get("previewId") == token
                    and page.get("expiresAt") == expires
                    and page.get("counts") == counts
                    and page.get("errors") == []
                )
                direct.extend(page["direct"])
                derived.extend(page["derived"])
            check(
                len(direct) == counts.get("direct")
                and len(derived) == counts.get("derived")
            )
            check(
                all(
                    isinstance(c.get("key"), str) and isinstance(c.get("field"), str)
                    for c in direct
                )
            )
            cells = {(c["key"], c["field"]) for c in direct}
            keys = {key for key, _ in cells}
            check(
                0 < len(cells) == len(direct) <= 1000
                and len(keys) == counts.get("affectedRows")
            )
            if op == "preview":
                expected = {
                    (c["key"], c["field"]): (c["expect"], c["set"])
                    for c in query["changes"]
                }
                check(
                    cells == expected.keys()
                    and all(
                        (c.get("before"), c.get("after"))
                        == expected[c["key"], c["field"]]
                        for c in direct
                    )
                )
            sums = self._summaries(derived)
            p = Preview(
                self._name,
                self._rev,
                token,
                expires,
                len(keys),
                len(cells),
                tuple(map(self._diff, direct)),
                tuple(map(self._diff, derived)),
                sums,
            )
        except ASheetError:
            if isinstance(token, str) and not any(
                other == token for _, other, _ in self._active.values()
            ):
                with suppress(ASheetError):
                    self._call("cancel", reason="cleanup", previewId=token)
            raise
        self._active[id(p)] = (weakref.ref(p), token, staged)
        return p

    def _diff(self, item):
        item = item.copy()
        check("before" in item and "after" in item)
        if "summary" in item:
            convert = number
        else:
            check(
                isinstance(item.get("key"), str) and item.get("field") in self._fields
            )

            def convert(v):
                return decode(self._fields[item["field"]], v)

        for k in ("before", "after"):
            item[k] = convert(item[k])
        if "delta" in item:
            item["delta"] = number(item["delta"])
        return MappingProxyType(item)

    def _summaries(self, derived):
        baseline = self._meta["summaries"]
        sums = {
            k: dict(before=v, after=v, delta=Decimal(0)) for k, v in baseline.items()
        }
        seen = set()
        for item in derived:
            if "summary" not in item:
                continue
            key = item["summary"]
            check(
                key in baseline
                and key not in seen
                and number(item.get("before")) == baseline[key]
            )
            seen.add(key)
            after = number(item.get("after"))
            delta = number(item.get("delta"))
            with localcontext() as ctx:
                ctx.prec = 128
                check(after - baseline[key] == delta, "Unverified summary delta")
            sums[key].update(after=after, delta=delta)
        return MappingProxyType({k: MappingProxyType(v) for k, v in sums.items()})

    def _validate(self, p):
        entry = self._active.get(id(p))
        if not entry or entry[0]() is not p or p.expires_at <= time.time():
            raise PreviewExpired()
        return entry[2]

    def _retire(self, token):
        self._active = {
            i: entry for i, entry in self._active.items() if entry[1] != token
        }

    def cancel(self, p=None):
        self._guard()
        if p is None:
            self._discard(draft_only=True)
            self._draft.clear()
            return
        self._validate(p)
        result = self._call("cancel", previewId=p.preview_id)
        check(result.get("cancelled") is True)
        self._retire(p.preview_id)

    def explain(self, *, key=None, field=None, summary=None, preview=None, depth=1):
        self._guard()
        if (field is None) == (summary is None) or (field is not None and key is None):
            raise InvalidValue("Provide key and field, or summary with optional key")
        if type(depth) is not int or not 1 <= depth <= 8:
            raise InvalidValue("Expected depth 1..8")
        args = {
            k: string(v)
            for k, v in dict(key=key, field=field, summary=summary).items()
            if v is not None
        }
        if preview is not None:
            self._validate(preview)
            args.update(baseRevision=self._rev, changes=self._changes(preview))
        return self._call("explain", revision=self._rev, depth=depth, **args)

    def _changes(self, p):
        return [
            dict(
                key=c["key"],
                field=c["field"],
                expect=encode(self._fields[c["field"]], c["before"]),
                set=encode(self._fields[c["field"]], c["after"]),
            )
            for c in p.direct
        ]

    def receipt(self, request_id):
        self._guard()
        return self._receipt(
            self._call("receipt", requestId=identifier(request_id)), request_id
        )

    def _receipt(self, data, request_id, p=None):
        base, token = data.get("baseRevision"), data.get("previewId")
        check(
            data.get("book") == self._name
            and data.get("requestId") == request_id
            and data.get("committed") is True
            and isinstance(token, str)
            and token
            and type(base) is int
            and base > 0
            and type(data.get("revision")) is int
            and data["revision"] == base + 1
            and data.get("auditId") == data["revision"],
            "Invalid commit receipt",
        )
        if p is not None:
            check(base == p.base_revision and token == p.preview_id, "Receipt mismatch")
        return Receipt(self._name, request_id, token, base, data["revision"], True)

    def _recover(self, p, request_id):
        # Never retry commit. Verify the original receipt against persisted history.
        try:
            data = self._call("receipt", reason="recovery", requestId=request_id)
            receipt = self._receipt(data, request_id, p)
            latest = self._call("head", reason="recovery")["revision"]
            check(latest >= receipt.revision)
            page = next(
                pages(
                    self._call,
                    "history",
                    dict(revision=receipt.revision),
                    ["entries"],
                    "recovery",
                )
            )
            entry = page["entries"][0]
            expected = [
                dict(key=c["key"], field=c["field"], before=c["expect"], after=c["set"])
                for c in self._changes(p)
            ]
            check(entry.get("direct") == expected)
            return replace(receipt, latest_revision=latest)
        except ASheetError as exc:
            self._unknown = request_id
            raise CommitUnknown(
                "Unverified commit. Check original request before writing.",
                revision=self._rev,
                request_id=request_id,
            ) from exc

    def commit(self, p, *, request_id=None):
        self._guard(write=True)
        if not self._validate(p) and self._draft:
            raise ASheetError("Pending draft", code="PENDING_CHANGES")
        request_id = str(uuid.uuid4()) if request_id is None else identifier(request_id)
        self.last_request_id = request_id
        try:
            data = self._call(
                "commit",
                requestId=request_id,
                baseRevision=self._rev,
                previewId=p.preview_id,
            )
            receipt = self._receipt(data, request_id, p)
        except (ProtocolError, CommitUnknown):
            receipt = self._recover(p, request_id)
        self._rev = self._meta["revision"] = receipt.revision
        self._meta["summaries"] = {k: v["after"] for k, v in p.summaries.items()}
        self._retire(p.preview_id)
        self._reset()
        return receipt
