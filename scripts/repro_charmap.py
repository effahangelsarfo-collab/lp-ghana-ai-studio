# -*- coding: utf-8 -*-
"""Reproduce the Windows cp1252 'charmap' UnicodeEncodeError and prove the fix.

Run with:  venv\\Scripts\\python.exe scripts\\repro_charmap.py
"""
import io
import sys

# Capture the REAL process stdout once, so our own diagnostics always reach the
# OS pipe even after we temporarily replace sys.stdout with a fake sink.
_real_out = sys.__stdout__


def log(*a):
    print(*a, file=_real_out, flush=True)


class _RawSink(io.RawIOBase):
    """A raw byte sink standing in for the Windows console device."""
    def __init__(self):
        self.data = b""

    def writable(self):
        return True

    def write(self, b):
        self.data += bytes(b)
        return len(b)

    def getvalue(self):
        return self.data


def simulate_cp1252_console():
    """Return a sys-like stdout that encodes as cp1252 (the bug source)."""
    sink = _RawSink()
    return io.TextIOWrapper(sink, encoding="cp1252", errors="strict"), sink


_OLD = []


def apply_entry_point_fix():
    """Identical guarded block to the one added to lp_ghana_ai_app.py /
    scripture_parser.py (detach-based, no 'closed file' regression)."""
    for _name in ("stdout", "stderr"):
        _stream = getattr(sys, _name, None)
        if _stream is None:
            continue
        if not (hasattr(_stream, "detach") or hasattr(_stream, "buffer")):
            continue
        try:
            if hasattr(_stream, "detach"):
                _src = _stream.detach()
            else:
                _src = _stream.buffer
            _new = io.TextIOWrapper(_src, encoding="utf-8", errors="replace")
        except Exception:
            continue
        _OLD.append(_stream)
        setattr(sys, _name, _new)


def attempt_print(label):
    try:
        # Print several Akan lines to prove the stream stays open (no
        # "I/O operation on closed file" regression from double-wrapping).
        for _line in ("Mmebusɛm", "Nkɔsoɔ", "Yohane 3:16 ɔ"):
            print(_line)
        sys.stdout.flush()
        log(f"  [{label}] multiple prints SUCCEEDED")
        return True
    except UnicodeEncodeError as exc:
        log(f"  [{label}] UnicodeEncodeError: {exc}")
        return False
    except ValueError as exc:
        log(f"  [{label}] ValueError (closed file?): {exc}")
        return False


log("=== Scenario 1: cp1252 console, NO fix (the original bug) ===")
cp_out, sink = simulate_cp1252_console()
sys.stdout = cp_out
ok1 = attempt_print("no-fix")

log("=== Scenario 2: cp1252 console, WITH entry-point fix ===")
cp_out2, sink2 = simulate_cp1252_console()
sys.stdout = cp_out2
apply_entry_point_fix()          # <-- the added fix
ok2 = attempt_print("with-fix")
if ok2:
    decoded = sink2.getvalue().decode("utf-8")
    log(f"  [with-fix] bytes recovered from sink decoded as UTF-8: {decoded!r}")

log("")
log("RESULT:", "FIX WORKS" if (not ok1 and ok2) else "INCONCLUSIVE")
sys.exit(0 if (not ok1 and ok2) else 1)
