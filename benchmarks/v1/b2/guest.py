"""Installed as asheet._session ONLY in G6's disposable read-only runtime."""

import json
import msvcrt
import os
import sys
import threading

from ._protocol import InvalidValue, LimitExceeded, ProtocolError, result

MAX_BYTES = 1 << 20
_lock = threading.Lock()
try:
    _out = os.fdopen(
        msvcrt.open_osfhandle(
            int(os.environ.pop("B2_WRITE")), os.O_BINARY | os.O_WRONLY
        ),
        "wb",
    )
    _in = sys.stdin.buffer
except (KeyError, ValueError, OSError, AttributeError) as exc:
    raise ProtocolError("Missing controlled channel") from exc


class LocalSession:
    """A script handle borrows the shared channel. It never starts a process."""

    def request(self, request, *, reason):
        try:
            wire = json.dumps(
                request, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
        except (ValueError, TypeError) as exc:
            raise InvalidValue() from exc
        if len(wire) > MAX_BYTES:
            raise LimitExceeded()
        with _lock:
            try:
                _out.write(reason.encode("ascii") + b"\t" + wire + b"\n")
                _out.flush()
                line = _in.readline(MAX_BYTES + 2)
                if not line.endswith(b"\n") or len(line) > MAX_BYTES + 1:
                    raise ProtocolError(
                        "Controlled channel closed or oversized response"
                    )
                return result(json.loads(line.decode("utf8")), request)
            except (ValueError, OSError, RecursionError) as exc:
                raise ProtocolError("Controlled channel failed") from exc

    def close(self):
        pass
