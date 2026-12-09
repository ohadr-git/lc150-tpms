"""Minimal dbus-python import doubles for offline unit tests.

These fakes intentionally do not emulate BlueZ. Hardware tests cover the real
D-Bus contract.
"""

import sys
import types


class DBusException(Exception):
    pass


class _Object:
    def __init__(self, bus=None, path=None, *args, **kwargs):
        self.bus = bus
        self.path = path


class _ServiceModule(types.ModuleType):
    Object = _Object

    @staticmethod
    def method(*args, **kwargs):
        return lambda function: function

    @staticmethod
    def signal(*args, **kwargs):
        return lambda function: function


class _GlibMainLoopModule(types.ModuleType):
    class DBusGMainLoop:
        def __init__(self, *args, **kwargs):
            pass

    @staticmethod
    def threads_init():
        pass


class _Dummy:
    def __init__(self, *args, **kwargs):
        pass

    def __call__(self, *args, **kwargs):
        return _Dummy()

    def __getattr__(self, name):
        return _Dummy()


service = _ServiceModule("dbus.service")
mainloop = types.ModuleType("dbus.mainloop")
glib = _GlibMainLoopModule("dbus.mainloop.glib")
mainloop.glib = glib
sys.modules["dbus.service"] = service
sys.modules["dbus.mainloop"] = mainloop
sys.modules["dbus.mainloop.glib"] = glib


def Array(value, signature=None):
    return list(value)


def ByteArray(value):
    return bytes(value)


def Boolean(value):
    return bool(value)


def UInt32(value):
    return int(value)


def UInt16(value):
    return int(value)


def ObjectPath(value):
    return str(value)


def String(value):
    return str(value)


def SystemBus(*args, **kwargs):
    return _Dummy()


def Interface(*args, **kwargs):
    return _Dummy()


exceptions = types.SimpleNamespace(DBusException=DBusException)
