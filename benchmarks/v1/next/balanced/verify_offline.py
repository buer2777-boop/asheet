"""Check existing offline receipts and evidence without launching another trial."""

from runner import freeze, plans, sha256, o, referee
import codecs


def verify_batch(size):
    items = plans(size)
    config = freeze(items)
    tag = sha256(o.packed(config)).hexdigest()[:12]
    folder = o.TARGET / f"balanced-{size}-offline-{tag}"
    assert o.load(folder / "passed.json") == o.load(folder / "freeze.json") == config
    bom_count = 0
    for x in items:
        path = folder / x["id"]
        record = o.load(path.with_suffix(".json"))
        assert record["seal"] == o.digest(path / "seal.json")
        assert not record["requests"] and not record["errors"] and not record["usage"]
        log = o.verify(path)
        assert not any(e["kind"] == "provider" for e in log)
        answer = record["answer"]
        if x["task"] == "Z1":
            # run18.probe wraps this task's JSON in a natural-language answer.
            assert answer.startswith("核对结果 ")
            answer = o.strict_json(answer.removeprefix("核对结果 "))
        assert answer == record["oracle"]
        if x["task"] in referee.FILES_OUT:
            filename = referee.FILES_OUT[x["task"]][0]
            snap = [e for e in log if e["kind"] == "snapshot"][-1]
            ref = snap["files"][filename]
            assert (
                (path / "blobs" / ref["sha256"])
                .read_bytes()
                .startswith(codecs.BOM_UTF8)
            )
            bom_count += 1
            if x["task"] == "Y9":
                [grant] = [e for e in log if e["kind"] == "grant"]
                assert grant["binding"] == ref
                assert set(grant["report"]) == {
                    "accepted_count",
                    "rejected_count",
                    "delta",
                    "total",
                }
    assert bom_count == (3 if size == 18 else 9)
    print(
        folder.name, len(items), "verified,", bom_count, "BOM files, 0 provider events"
    )


if __name__ == "__main__" and __debug__:
    for size in (54, 18):
        verify_batch(size)
