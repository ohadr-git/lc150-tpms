"""BlueZ pairing, bond checks and local pairing-window control.

Headless pairing uses NoInputNoOutput. This provides encrypted links but does
not authenticate a nearby active attacker. The limitation is explicit in the
protocol and operations documentation.
"""

import json
import logging
import os
import socket
import threading
import time
from pathlib import Path

import dbus
import dbus.service

AGENT_MANAGER_IFACE = "org.bluez.AgentManager1"
AGENT_IFACE = "org.bluez.Agent1"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
DBUS_PROP_IFACE = "org.freedesktop.DBus.Properties"

PAIRABLE_VERIFY_TIMEOUT_SEC = 2.0
PAIRABLE_VERIFY_INTERVAL_SEC = 0.05
# A single false read can arrive before BlueZ applies a late bondable reply.
# Require the adapter to remain non-pairable for a stable window before the
# window is considered closed.
PAIRABLE_STABLE_SEC = PAIRABLE_VERIFY_TIMEOUT_SEC


class BlueZAgent(dbus.service.Object):
    def __init__(self, bus, path, controller):
        self.controller = controller
        super().__init__(bus, path)

    @dbus.service.method(AGENT_IFACE, in_signature="", out_signature="")
    def Release(self):
        logging.info("BlueZ pairing agent released")

    @dbus.service.method(AGENT_IFACE, in_signature="", out_signature="")
    def Cancel(self):
        logging.info("BlueZ pairing request cancelled")

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        raise dbus.exceptions.DBusException("org.bluez.Error.Rejected")

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        raise dbus.exceptions.DBusException("org.bluez.Error.Rejected")

    @dbus.service.method(AGENT_IFACE, in_signature="os", out_signature="")
    def DisplayPinCode(self, device, pincode):
        logging.info("BlueZ requested a legacy PIN display; NoInputNoOutput cannot display it")

    @dbus.service.method(AGENT_IFACE, in_signature="ouq", out_signature="")
    def DisplayPasskey(self, device, passkey, entered):
        logging.info("BlueZ requested passkey display; NoInputNoOutput cannot display it")

    @dbus.service.method(AGENT_IFACE, in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        if not self.controller.pairing_allowed(device):
            raise dbus.exceptions.DBusException("org.bluez.Error.Rejected")

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        if not self.controller.pairing_allowed(device):
            raise dbus.exceptions.DBusException("org.bluez.Error.Rejected")


class SecurityController:
    def __init__(
        self,
        adapter_properties=None,
        agent_manager=None,
        device_lookup=None,
        bus=None,
        agent_path="/org/bluez/lc150_agent",
        control_socket=None,
        clock=time.monotonic,
        advertising=None,
        sleeper=time.sleep,
        verify_clock=None,
    ):
        self.adapter = adapter_properties
        self.agent_manager = agent_manager
        self.device_lookup = device_lookup
        self.bus = bus
        self.agent_path = agent_path
        self.control_socket = control_socket
        self.clock = clock
        # Optional object with set_discoverable(seconds) and clear_discoverable().
        # While the pairing window is open the advertisement is general
        # discoverable, so phones list the Pi in their Bluetooth settings.
        self.advertising = advertising
        self.sleeper = sleeper
        self.verify_clock = verify_clock if verify_clock is not None else time.monotonic
        self.deadline = 0.0
        self.adapter_pairable = None
        self.pairable_stable = None
        self.agent = None
        self.control_server = None

    @classmethod
    def from_bus(cls, bus, adapter_path, control_socket, advertising=None):
        adapter = dbus.Interface(bus.get_object("org.bluez", adapter_path), DBUS_PROP_IFACE)
        manager = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"), AGENT_MANAGER_IFACE)

        def lookup(device_path):
            return dbus.Interface(bus.get_object("org.bluez", device_path), DBUS_PROP_IFACE)

        return cls(
            adapter_properties=adapter,
            agent_manager=manager,
            device_lookup=lookup,
            bus=bus,
            control_socket=control_socket,
            advertising=advertising,
        )

    def start(self):
        if self.agent_manager is not None and self.bus is not None:
            self.agent = BlueZAgent(self.bus, self.agent_path, self)
            self.agent_manager.RegisterAgent(self.agent_path, "NoInputNoOutput")
            try:
                self.agent_manager.RequestDefaultAgent(self.agent_path)
            except Exception as error:
                logging.warning("Could not make the pairing agent default: %s", error)
        self.close_pairing_window()
        if self.adapter is not None:
            status = self.status()
            if status["pairable"] is not False or status["pairable_stable"] is not True:
                raise RuntimeError(
                    "BlueZ adapter pairability could not be confirmed false "
                    f"(Pairable={status['pairable']!r}, "
                    f"stable={status['pairable_stable']!r})"
                )
        if self.control_socket:
            self.control_server = LocalControlServer(self.control_socket, self)
            self.control_server.start()

    def _read_pairable(self):
        if self.adapter is None:
            return None
        try:
            return bool(self.adapter.Get(ADAPTER_IFACE, "Pairable"))
        except Exception as error:
            logging.warning("Could not read adapter Pairable: %s", error)
            return None

    def _verify_pairable_false(self):
        if self.adapter is None:
            self.pairable_stable = None
            return None
        deadline = self.verify_clock() + PAIRABLE_VERIFY_TIMEOUT_SEC
        stable_since = None
        self.pairable_stable = None
        while True:
            pairable = self._read_pairable()
            self.adapter_pairable = pairable
            now = self.verify_clock()
            if pairable is False:
                if stable_since is None:
                    stable_since = now
                    deadline = max(deadline, now + PAIRABLE_STABLE_SEC)
                elif now - stable_since >= PAIRABLE_STABLE_SEC:
                    self.pairable_stable = True
                    return False
            else:
                stable_since = None
            if now >= deadline:
                if pairable is False:
                    logging.error(
                        "Adapter Pairable did not stay false while the pairing window was closed"
                    )
                else:
                    logging.error(
                        "Adapter Pairable is %s while the pairing window is closed",
                        pairable,
                    )
                self.pairable_stable = False
                return pairable if pairable is not False else None
            self.sleeper(PAIRABLE_VERIFY_INTERVAL_SEC)

    def open_pairing_window(self, seconds=60):
        if not isinstance(seconds, int) or isinstance(seconds, bool) or not 5 <= seconds <= 300:
            raise ValueError("pairing window must be between 5 and 300 seconds")
        if self.adapter is None:
            raise RuntimeError("no BlueZ adapter")
        self.adapter.Set(ADAPTER_IFACE, "PairableTimeout", dbus.UInt32(seconds))
        self.adapter.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(True))
        # BlueZ's per-advertisement Discoverable property is not enough for
        # Android's Bluetooth settings scan on every adapter. Set the
        # adapter-level flags too, bounded by the same timeout.
        self.adapter.Set(ADAPTER_IFACE, "DiscoverableTimeout", dbus.UInt32(seconds))
        self.adapter.Set(ADAPTER_IFACE, "Discoverable", dbus.Boolean(True))
        self.deadline = self.clock() + seconds
        self.pairable_stable = None
        if self.advertising is not None:
            self.advertising.set_discoverable(seconds)
        logging.info("Pairing window opened for %s seconds", seconds)
        return self.status()

    def close_pairing_window(self):
        self.deadline = 0.0
        if self.adapter is not None:
            try:
                self.adapter.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(False))
                self.adapter.Set(ADAPTER_IFACE, "PairableTimeout", dbus.UInt32(0))
                self.adapter.Set(ADAPTER_IFACE, "Discoverable", dbus.Boolean(False))
                self.adapter.Set(ADAPTER_IFACE, "DiscoverableTimeout", dbus.UInt32(0))
            except Exception as error:
                logging.warning("Could not close pairing window: %s", error)
        if self.advertising is not None:
            try:
                self.advertising.clear_discoverable()
            except Exception as error:
                logging.warning("Could not stop discoverable advertising: %s", error)
        self.pairable_stable = None
        self._verify_pairable_false()
        return self.status()

    def is_pairing_window_open(self):
        if self.deadline <= 0:
            return False
        if self.clock() >= self.deadline:
            self.deadline = 0.0
            return False
        return True

    def pairing_allowed(self, device):
        return self.is_pairing_window_open()

    def authorize_device(self, device_path):
        if not device_path or self.device_lookup is None:
            return False
        try:
            properties = self.device_lookup(str(device_path))
            paired = properties.Get(DEVICE_IFACE, "Paired")
            bonded = properties.Get(DEVICE_IFACE, "Bonded")
            return bool(paired) and bool(bonded)
        except Exception as error:
            logging.warning("Could not verify BLE peer %s: %s", device_path, error)
            return False

    def status(self):
        remaining = max(0, int(self.deadline - self.clock())) if self.deadline else 0
        is_open = self.is_pairing_window_open()
        pairable = self._read_pairable()
        self.adapter_pairable = pairable
        return {
            "open": is_open,
            "seconds_remaining": remaining,
            "pairable": pairable,
            "pairable_stable": self.pairable_stable,
        }

    def stop(self):
        self.close_pairing_window()
        if self.control_server is not None:
            self.control_server.stop()
        if self.agent_manager is not None and self.agent is not None:
            try:
                self.agent_manager.UnregisterAgent(self.agent_path)
            except Exception as error:
                logging.warning("Could not unregister pairing agent: %s", error)


class LocalControlServer:
    """Root/local-user pairing control over a Unix socket.

    Filesystem permissions are the authorization boundary. The socket is mode
    0600 and the CLI is intended to run through sudo on the Pi.
    """

    def __init__(self, socket_path, controller):
        self.socket_path = Path(socket_path)
        self.controller = controller
        self.socket = None
        self.thread = None
        self.stopping = threading.Event()

    def start(self):
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        self.socket.listen(2)
        self.socket.settimeout(0.5)
        self.thread = threading.Thread(target=self._run, name="tpms-control", daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stopping.is_set():
            try:
                connection, _ = self.socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with connection:
                connection.settimeout(2.0)
                data = bytearray()
                try:
                    while b"\n" not in data and len(data) < 256:
                        chunk = connection.recv(256)
                        if not chunk:
                            break
                        data.extend(chunk)
                    try:
                        response = self.handle(
                            bytes(data).decode("utf-8", errors="replace").strip()
                        )
                    except Exception as error:
                        logging.exception("Pairing control request failed: %s", error)
                        response = f"ERR {error}"
                    connection.sendall((response + "\n").encode("utf-8"))
                except OSError:
                    continue

    def handle(self, line):
        parts = line.split()
        if parts == ["status"]:
            return "OK " + json.dumps(self.controller.status(), sort_keys=True)
        if parts == ["close"]:
            return "OK " + json.dumps(self.controller.close_pairing_window(), sort_keys=True)
        if len(parts) == 2 and parts[0] == "pair":
            try:
                seconds = int(parts[1])
                result = self.controller.open_pairing_window(seconds)
            except (ValueError, RuntimeError, dbus.exceptions.DBusException) as error:
                return f"ERR {error}"
            return "OK " + json.dumps(result, sort_keys=True)
        return "ERR expected: pair <5-300> | close | status"

    def stop(self):
        self.stopping.set()
        if self.socket is not None:
            try:
                self.socket.close()
            except OSError:
                pass
        if self.thread is not None:
            self.thread.join(timeout=2.0)
        try:
            self.socket_path.unlink()
        except OSError:
            pass
