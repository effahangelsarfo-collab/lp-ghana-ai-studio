# -*- coding: utf-8 -*-
"""Diagnose why the local PyInstaller entry point exits silently."""
import runpy
import sys
import traceback

print("WRAPPER_START", flush=True)
try:
    runpy.run_module("PyInstaller.__main__", run_name="__main__")
except SystemExit as exc:
    print("WRAPPER_SYSTEMEXIT", repr(exc.code), flush=True)
    traceback.print_stack(file=sys.__stderr__)
    raise
except BaseException:
    print("WRAPPER_EXCEPTION", flush=True)
    traceback.print_exc(file=sys.__stderr__)
    raise
print("WRAPPER_END", flush=True)
