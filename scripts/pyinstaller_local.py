# -*- coding: utf-8 -*-
"""Run PyInstaller without its isolated helper subprocesses.

This environment kills helper processes spawned by PyInstaller (exit 259),
which breaks Analysis before it can collect anything. This shim makes isolated
calls execute in-process. Output is a normal PyInstaller onefile build.
"""
import runpy
import sys

import PyInstaller.isolated as isolated


def _call(function, *args, **kwargs):
    return function(*args, **kwargs)


class _LocalPython:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def call(self, function, *args, **kwargs):
        return function(*args, **kwargs)


isolated.call = _call
isolated.decorate = lambda function: function
isolated.Python = _LocalPython

# Without process isolation, several PySide6 hooks create a QCoreApplication
# in the same process. Reuse the first instance instead of raising
# "Please destroy the QCoreApplication singleton".
try:
    from PySide6 import QtCore as _QtCore
    from PySide6 import QtWidgets as _QtWidgets

    def _reuse(cls):
        def factory(*args, **kwargs):
            return cls.instance() or cls(*args, **kwargs)
        for attr in ("instance", "exec", "processEvents", "exit", "quit"):
            if hasattr(cls, attr):
                setattr(factory, attr, getattr(cls, attr))
        return factory

    _QtCore.QCoreApplication = _reuse(_QtCore.QCoreApplication)
    _QtWidgets.QApplication = _reuse(_QtWidgets.QApplication)
except Exception:
    pass

sys.argv[0] = "pyinstaller"
runpy.run_module("PyInstaller.__main__", run_name="__main__")
