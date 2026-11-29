"""Minimal PySide6 stand-in so controller logic can be tested without a display."""
import sys
import types
from unittest.mock import MagicMock


class _Bound:
    def __init__(self):
        self.slots = []

    def connect(self, fn):
        self.slots.append(fn)

    def emit(self, *a):
        for fn in list(self.slots):
            fn(*a)


class Signal:
    def __init__(self, *a):
        pass

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, owner):
        if obj is None:
            return self
        return obj.__dict__.setdefault("_sig_" + self.name, _Bound())


class _Meta(type):
    def __getattr__(cls, name):
        return MagicMock()


class _Any(metaclass=_Meta):
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return MagicMock()


class QWidget(_Any):
    def __init__(self, *a, **k):
        self.__dict__["_vis"] = False

    def show(self):
        self.__dict__["_vis"] = True

    def hide(self):
        self.__dict__["_vis"] = False

    def isVisible(self):
        return self.__dict__["_vis"]


class QObject(_Any):
    pass


class QTimer(_Any):
    fired = []

    @staticmethod
    def singleShot(ms, fn):
        QTimer.fired.append((ms, fn))


def install():
    mods = {}
    for name in ("QtCore", "QtGui", "QtWidgets"):
        m = types.ModuleType("PySide6." + name)
        m.__getattr__ = lambda n: type(n, (_Any,), {})
        mods[name] = m
    mods["QtCore"].Signal = Signal
    mods["QtCore"].QObject = QObject
    mods["QtCore"].QTimer = QTimer
    mods["QtCore"].Qt = MagicMock()
    mods["QtWidgets"].QWidget = QWidget
    root = types.ModuleType("PySide6")
    root.QtCore, root.QtGui, root.QtWidgets = mods["QtCore"], mods["QtGui"], mods["QtWidgets"]
    sys.modules["PySide6"] = root
    for name, m in mods.items():
        sys.modules["PySide6." + name] = m
