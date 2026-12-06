"""Minimal GLib surface used by the daemon import."""


class _MainLoop:
    def run(self):
        return None

    def quit(self):
        return None


class _GLib:
    MainLoop = _MainLoop


GLib = _GLib()
