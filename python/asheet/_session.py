"""One synchronous UTF-8 JSON Lines connection. No file-mode fallback."""

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import subprocess
from threading import Lock
from time import monotonic_ns

from ._protocol import (
    ASheetError,
    ConnectionTimeout,
    InvalidValue,
    LimitExceeded,
    ProtocolError,
    result,
)

MAX_BYTES = 1 << 20
_LOG = logging.getLogger("asheet.session")


class LocalSession:
    def __init__(self):
        self._lock = Lock()
        self._worker = ThreadPoolExecutor(max_workers=1)
        self._process = None
        self._exe = os.environ.get("ASHEET_CLI", "asheet")
        self._timeout = 30
        self._sequence = 0

    @staticmethod
    def _exchange(process, wire):
        process.stdin.write(wire)
        process.stdin.flush()
        return process.stdout.readline(MAX_BYTES + 3)

    def request(self, request, *, reason):
        with self._lock:
            self._sequence += 1
            start = monotonic_ns()
            wire = line = b""
            error = None
            try:
                wire = (
                    json.dumps(
                        request, ensure_ascii=False, separators=(",", ":")
                    ).encode()
                    + b"\n"
                )
                if len(wire) > MAX_BYTES + 1:
                    raise LimitExceeded("Request exceeds 1 MiB")
                line = self._send(wire)
                if (
                    not line.endswith(b"\n")
                    or len(line.removesuffix(b"\n").removesuffix(b"\r")) > MAX_BYTES
                ):
                    self._stop(force=True)
                    raise ProtocolError("Incomplete or oversized session response")
                return result(json.loads(line.decode("utf-8")), request)
            except (ValueError, RecursionError) as exc:
                error = "INVALID_JSON"
                if not wire:
                    raise InvalidValue("Invalid request encoding") from exc
                raise ProtocolError("Invalid session JSON") from exc
            except ASheetError as exc:
                error = exc.code
                raise
            finally:
                _LOG.debug(
                    "seq=%d op=%s reason=%s revision=%s request_id=%s tx=%d rx=%d start_ns=%d end_ns=%d error=%s",
                    self._sequence,
                    request["op"],
                    reason,
                    request.get("revision", request.get("baseRevision")),
                    request.get("requestId"),
                    len(wire),
                    len(line),
                    start,
                    monotonic_ns(),
                    error,
                )

    def _send(self, wire):
        try:
            if self._process is None:
                self._process = subprocess.Popen(
                    [self._exe, "session"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                )
            future = self._worker.submit(self._exchange, self._process, wire)
            return future.result(timeout=self._timeout)
        except TimeoutError as exc:
            self._stop(force=True)
            raise ConnectionTimeout("ASheet session timed out") from exc
        except OSError as exc:
            self._stop(force=True)
            raise ProtocolError("Cannot communicate with asheet session") from exc

    def _stop(self, *, force):
        process, self._process = self._process, None
        if process is None:
            return
        if force:
            process.kill()
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()

    def close(self):
        with self._lock:
            self._stop(force=False)
            self._worker.shutdown()
