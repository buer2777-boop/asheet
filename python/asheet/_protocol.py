"""M3 wire types and public errors."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re
from collections.abc import Mapping


class ASheetError(Exception):
    code = "ASHEET_ERROR"

    def __init__(self, message=None, *, code=None, revision=None, request_id=None):
        self.code = code or self.code
        self.message = message or self.code
        self.revision = revision
        self.request_id = request_id
        super().__init__(self.message)


class NotFound(ASheetError):
    code = "NOT_FOUND"


class InvalidValue(ASheetError):
    code = "INVALID_VALUE"


class ReadOnly(ASheetError):
    code = "READ_ONLY"


class NoChanges(ASheetError):
    code = "NO_CHANGES"


class LimitExceeded(ASheetError):
    code = "LIMIT_EXCEEDED"


class VersionConflict(ASheetError):
    code = "VERSION_CONFLICT"


class PreviewExpired(ASheetError):
    code = "PREVIEW_EXPIRED"


class PermissionDenied(ASheetError):
    code = "FORBIDDEN"


class CommitUnknown(ASheetError):
    code = "COMMIT_UNKNOWN"


class ProtocolError(ASheetError):
    code = "PROTOCOL_ERROR"


class ConnectionTimeout(ProtocolError):
    code = "TIMEOUT"


_ERRORS = {
    cls.code: cls
    for cls in (
        NotFound,
        InvalidValue,
        ReadOnly,
        NoChanges,
        LimitExceeded,
        VersionConflict,
        PreviewExpired,
        PermissionDenied,
        CommitUnknown,
        ProtocolError,
        ConnectionTimeout,
    )
}
_ERRORS.update(
    REQUEST_NOT_FOUND=NotFound,
    PERMISSION_DENIED=PermissionDenied,
    INPUT_OUT_OF_RANGE=InvalidValue,
    SCALE_EXCEEDED=InvalidValue,
    PRECISION_EXCEEDED=InvalidValue,
    TYPE_ERROR=InvalidValue,
)


def check(condition, message="Malformed M3 response"):
    if not condition:
        raise ProtocolError(message)


def result(reply, request):
    check(isinstance(reply, dict))
    if reply.get("ok") is False:
        err = reply.get("error")
        check(
            isinstance(err, dict) and isinstance(err.get("code"), str) and err["code"]
        )
        code = err["code"]
        raise _ERRORS.get(code, ASheetError)(
            err.get("message"),
            code=code,
            request_id=request.get("requestId"),
            revision=err.get(
                "revision", request.get("revision", request.get("baseRevision"))
            ),
        )
    data = reply.get("result")
    check(reply.get("ok") is True and isinstance(data, dict))
    check(data.get("book") == request["book"])
    rev = data.get("revision")
    check(type(rev) is int and rev > 0 and rev == request.get("revision", rev))
    return data


def string(value):
    if not isinstance(value, str):
        raise InvalidValue("Expected a string")
    return value


def identifier(value):
    if not string(value).strip() or len(value.encode()) > 256:
        raise InvalidValue("Invalid M3 identifier")
    return value


def number(value):
    check(
        isinstance(value, str)
        and re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", value)
    )
    return Decimal(value)


def encode(field, value):
    if value is None:
        return None
    kind = field.get("type")
    if kind == "string" and isinstance(value, str) and "\r" not in value:
        return value
    if kind in ("boolean", None) and type(value) is bool:
        return value
    if kind == "date" and isinstance(value, str):
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    if kind == "integer" and type(value) is int and -(2**63) <= value < 2**63:
        return str(value)
    # M3 formulas are either numeric (decimal-v1) or boolean.
    if kind is None or kind.startswith("decimal("):
        if type(value) is int or isinstance(value, Decimal):
            amount = Decimal(value)
            if amount.is_finite():
                precision, scale = map(int, kind[8:-1].split(",")) if kind else (512, 0)
                places = -amount.as_tuple().exponent
                if places <= (scale if kind else 512) and (
                    not amount or amount.adjusted() < precision - scale
                ):
                    return format(amount or Decimal(0), f".{scale}f" if kind else "f")
    raise InvalidValue(f"Invalid value for {field['name']} ({kind or 'formula'})")


def decode(field, value):
    if value is None:
        return None
    kind = field.get("type")
    if kind is None:
        return value if type(value) is bool else number(value)
    if kind == "integer":
        check(isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,19}", value))
        value = int(value)
    if kind.startswith("decimal("):
        value = number(value)
    try:
        encode(field, value)
    except InvalidValue as exc:
        raise ProtocolError(str(exc)) from exc
    return value


@dataclass(frozen=True, slots=True, weakref_slot=True)
class Preview:
    book: str
    base_revision: int
    preview_id: str
    expires_at: int
    count: int
    changed_cells: int
    direct: tuple[Mapping, ...]
    derived: tuple[Mapping, ...]
    summaries: Mapping

    @property
    def total(self):
        check("total" in self.summaries, "No verified total summary")
        return self.summaries["total"]["after"]

    @property
    def delta(self):
        check("total" in self.summaries, "No verified total summary")
        return self.summaries["total"]["delta"]


@dataclass(frozen=True, slots=True)
class Receipt:
    book: str
    request_id: str
    preview_id: str
    base_revision: int
    revision: int
    committed: bool
    latest_revision: int | None = None
