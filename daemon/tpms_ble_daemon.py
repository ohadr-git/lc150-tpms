#!/usr/bin/env python3
"""LC150 TPMS BLE Gateway Daemon (D-Bus/BlueZ, GLib main loop, rtl_433)."""

import atexit
from datetime import datetime, timezone
import json
import logging
import os
import subprocess
import sys
import threading
import time

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

import tpms_core
import tuning

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

BOOT_DIR = "/boot/firmware" if os.path.exists("/boot/firmware") else "/boot"
CONFIG_FILE = os.path.join(BOOT_DIR, "tpms_config.json")

RTL_CMD = [
    "rtl_433",
    "-f", "433.92M",
    "-s", "250k",
    "-C", "si",
    "-M", "time:unix",
    "-M", "level",
    "-F", "json"
]

UART_SVC_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
UART_RX_UUID  = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
UART_TX_UUID  = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

BLUEZ_SERVICE_NAME = "org.bluez"
GATT_MANAGER_IFACE = "org.bluez.GattManager1"
DBUS_OM_IFACE      = "org.freedesktop.DBus.ObjectManager"
DBUS_PROP_IFACE    = "org.freedesktop.DBus.Properties"
GATT_SERVICE_IFACE = "org.bluez.GattService1"
GATT_CHRC_IFACE    = "org.bluez.GattCharacteristic1"
LE_ADVERTISING_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
LE_ADVERTISEMENT_IFACE       = "org.bluez.LEAdvertisement1"

state_lock = threading.Lock()
outbox_lock = threading.Lock()
rtl_proc = None
tx_characteristic = None
engine = None
outbox = None
mainloop = None
exit_code = 0


def get_build_id():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        res = subprocess.run(
            ["git", "-C", repo_root, "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        sha = res.stdout.strip()
        return sha if sha else "unknown"
    except Exception:
        return "unknown"


def cleanup_rtl():
    global rtl_proc
    if rtl_proc and rtl_proc.poll() is None:
        rtl_proc.terminate()
        try:
            rtl_proc.wait(timeout=2)
        except Exception:
            rtl_proc.kill()


atexit.register(cleanup_rtl)


def is_mount_readonly(path):
    try:
        with open("/proc/mounts", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 4 and parts[1] == path:
                    return "ro" in parts[3].split(",")
    except Exception:
        pass
    return False


def _with_boot_rw(fn):
    was_ro = is_mount_readonly(BOOT_DIR)
    try:
        if was_ro:
            subprocess.run(["sudo", "mount", "-o", "remount,rw", BOOT_DIR], check=False)
        fn()
    finally:
        if was_ro:
            subprocess.run(["sudo", "mount", "-o", "remount,ro", BOOT_DIR], check=False)


def persist_config(cfg):
    def _write():
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_FILE)
        logging.info("Config persisted to boot partition")

    try:
        _with_boot_rw(_write)
    except Exception as e:
        logging.error("Persist error: %s", e)


def rename_corrupt_config(src, dst):
    def _rename():
        os.replace(src, dst)
        logging.error("Renamed corrupt config %s -> %s", src, dst)

    try:
        _with_boot_rw(_rename)
    except Exception as e:
        logging.error("Corrupt config rename error: %s", e)


def load_config():
    utc_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cfg, cfg_err = tpms_core.load_config_file(
        CONFIG_FILE,
        exists_fn=os.path.exists,
        read_fn=lambda p: open(p, "r", encoding="utf-8").read(),
        write_fn=persist_config,
        rename_corrupt_fn=rename_corrupt_config,
        utc_stamp=utc_stamp,
    )
    if cfg_err:
        logging.warning("Config warning: %s", cfg_err)
    logging.info("Loaded config: Active=%s", cfg.get("active_profile"))
    return cfg, cfg_err


def _post_config():
    with outbox_lock:
        if outbox:
            outbox.post_config()


def _post_state():
    with outbox_lock:
        if outbox:
            outbox.post_state()


def _post_wizard():
    with outbox_lock:
        if outbox:
            outbox.post_wizard()


def _post_heard():
    with outbox_lock:
        if outbox:
            outbox.post_heard()


def _post_ack(ack):
    with outbox_lock:
        if outbox:
            extra = {k: v for k, v in ack.items() if k not in ("cmd", "ok", "error")}
            outbox.post_ack(ack["cmd"], ack["ok"], ack.get("error"), **extra)


class Characteristic(dbus.service.Object):
    def __init__(self, bus, index, uuid, flags, service):
        self.path = f"{service.path}/char{index}"
        self.bus, self.uuid, self.service, self.flags, self.notifying = bus, uuid, service, flags, False
        super().__init__(bus, self.path)

    def get_properties(self):
        return {GATT_CHRC_IFACE: {"Service": self.service.get_path(), "UUID": self.uuid, "Flags": self.flags}}

    def get_path(self):
        return dbus.ObjectPath(self.path)

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != GATT_CHRC_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs")
        return self.get_properties()[GATT_CHRC_IFACE]

    @dbus.service.method(GATT_CHRC_IFACE)
    def StartNotify(self):
        self.notifying = True
        logging.info("BLE client subscribed")
        _post_config()
        _post_state()
        with state_lock:
            wiz_active = engine.wizard.active if engine else False
        if wiz_active:
            _post_wizard()

    @dbus.service.method(GATT_CHRC_IFACE)
    def StopNotify(self):
        self.notifying = False
        logging.info("BLE client unsubscribed")


class UartTxCharacteristic(Characteristic):
    def __init__(self, bus, index, service):
        super().__init__(bus, index, UART_TX_UUID, ["notify"], service)

    def send_chunk(self, chunk):
        if not self.notifying:
            return False
        try:
            self.PropertiesChanged(GATT_CHRC_IFACE, {"Value": dbus.ByteArray(chunk)}, [])
            return True
        except Exception as e:
            logging.error("BLE send err: %s", e)
            return False

    @dbus.service.signal(DBUS_PROP_IFACE, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass


class UartRxCharacteristic(Characteristic):
    def __init__(self, bus, index, service):
        super().__init__(bus, index, UART_RX_UUID, ["write", "write-without-response"], service)
        self.rx_buffer = tpms_core.RxLineBuffer()

    @dbus.service.method(GATT_CHRC_IFACE, in_signature="aya{sv}")
    def WriteValue(self, value, options):
        try:
            if options and "mtu" in options:
                with outbox_lock:
                    if outbox:
                        outbox.update_mtu(int(options["mtu"]))
            lines = self.rx_buffer.feed(bytes(value))
            now = time.time()
            for cmd in lines:
                logging.info("Command received: %s", cmd[:60])
                with state_lock:
                    ack, effects = engine.handle_command(cmd, now)
                _post_ack(ack)
                if effects["config"]:
                    _post_config()
                if effects["wizard"]:
                    _post_wizard()
                if effects["state"]:
                    _post_state()
        except Exception as e:
            logging.error("BLE cmd execution err: %s", e)


class UartService(dbus.service.Object):
    def __init__(self, bus, index):
        global tx_characteristic
        self.path, self.bus, self.uuid, self.primary = f"/org/bluez/service{index}", bus, UART_SVC_UUID, True
        self.characteristics = []
        super().__init__(bus, self.path)
        tx_characteristic = UartTxCharacteristic(bus, 0, self)
        self.characteristics.extend([tx_characteristic, UartRxCharacteristic(bus, 1, self)])

    def get_properties(self):
        return {
            GATT_SERVICE_IFACE: {
                "UUID": self.uuid,
                "Primary": self.primary,
                "Characteristics": dbus.Array([c.get_path() for c in self.characteristics], signature="o"),
            }
        }

    def get_path(self):
        return dbus.ObjectPath(self.path)

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != GATT_SERVICE_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs")
        return self.get_properties()[GATT_SERVICE_IFACE]


class BleApplication(dbus.service.Object):
    def __init__(self, bus):
        self.path, self.services = "/", [UartService(bus, 0)]
        super().__init__(bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    @dbus.service.method(DBUS_OM_IFACE, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        res = {}
        for s in self.services:
            res[s.get_path()] = s.get_properties()
            for c in s.characteristics:
                res[c.get_path()] = c.get_properties()
        return res


class BleAdvertisement(dbus.service.Object):
    def __init__(self, bus, index):
        self.path = f"/org/bluez/advertisement{index}"
        self.bus = bus
        self.ad_type = "peripheral"
        self.service_uuids = [UART_SVC_UUID]
        self.local_name = "LC150-TPMS"
        super().__init__(bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {
            LE_ADVERTISEMENT_IFACE: {
                "Type": self.ad_type,
                "ServiceUUIDs": dbus.Array(self.service_uuids, signature="s"),
                "LocalName": dbus.String(self.local_name),
            }
        }

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != LE_ADVERTISEMENT_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs")
        return self.get_properties()[LE_ADVERTISEMENT_IFACE]

    @dbus.service.method(LE_ADVERTISEMENT_IFACE, in_signature="", out_signature="")
    def Release(self):
        pass


def _stderr_reader(pipe):
    for raw_line in pipe:
        line = raw_line.strip()
        if not line:
            continue
        logging.warning("rtl_433: %s", line)
        with state_lock:
            engine.sdr_last_error = line


def _mark_healthy_after_grace(proc):
    time.sleep(tuning.SDR_STARTUP_GRACE_S)
    if proc.poll() is None:
        with state_lock:
            if rtl_proc is proc and not engine.sdr_healthy:
                engine.sdr_healthy = True
                changed = True
            else:
                changed = False
        if changed:
            _post_state()


def rtl_433_worker():
    global rtl_proc
    while True:
        proc = None
        try:
            logging.info("Starting rtl_433: %s", " ".join(RTL_CMD))
            proc = subprocess.Popen(
                RTL_CMD,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            rtl_proc = proc
            threading.Thread(target=_stderr_reader, args=(proc.stderr,), daemon=True).start()
            threading.Thread(target=_mark_healthy_after_grace, args=(proc,), daemon=True).start()

            for line in proc.stdout:
                now = time.time()
                with state_lock:
                    engine.sdr_last_output_at = now
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                with state_lock:
                    flags = engine.on_tpms_frame(raw, now)
                if flags["wizard"]:
                    _post_wizard()
                if flags["state"]:
                    _post_state()
                if flags["heard"]:
                    _post_heard()
        except Exception as e:
            logging.error("rtl_433 worker error: %s", e)
            with state_lock:
                engine.sdr_last_error = str(e)
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                    proc.wait()
            with state_lock:
                was_healthy = engine.sdr_healthy
                engine.sdr_healthy = False
            if was_healthy:
                _post_state()
        logging.warning("rtl_433 exited; restarting in %.1fs...", tuning.RTL_RESTART_DELAY_S)
        time.sleep(tuning.RTL_RESTART_DELAY_S)


def _heartbeat_tick():
    now = time.time()
    with state_lock:
        engine.tick(now)
    _post_state()
    return True


def _quit_with_error(msg):
    global exit_code
    logging.error("%s", msg)
    exit_code = 1
    if mainloop:
        mainloop.quit()


def _on_bluez_owner_changed(new_owner):
    if not new_owner:
        _quit_with_error("BlueZ service owner disappeared; exiting")


def main():
    global engine, outbox, mainloop
    cfg, cfg_err = load_config()
    engine = tpms_core.TpmsEngine(
        config_data=cfg,
        config_error=cfg_err,
        build_id=get_build_id(),
        persist_fn=persist_config,
    )

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    mainloop = GLib.MainLoop()

    bus.watch_name_owner(BLUEZ_SERVICE_NAME, _on_bluez_owner_changed)

    adapter_path = "/org/bluez/hci0"
    adapter_props = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), DBUS_PROP_IFACE)
    adapter_props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True))

    service_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), GATT_MANAGER_IFACE)
    ad_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), LE_ADVERTISING_MANAGER_IFACE)
    app, ad = BleApplication(bus), BleAdvertisement(bus, 0)

    def _build_config():
        with state_lock:
            return engine.build_config_message()

    def _build_state():
        with state_lock:
            return engine.build_state_message(time.time())

    def _build_wizard():
        with state_lock:
            return engine.build_wizard_message(time.time())

    def _build_heard():
        with state_lock:
            return engine.build_heard_message(time.time())

    outbox = tpms_core.Outbox(
        send_chunk_fn=lambda chunk: tx_characteristic.send_chunk(chunk),
        schedule_idle_fn=GLib.idle_add,
        schedule_timeout_fn=GLib.timeout_add,
        builders={
            "config": _build_config,
            "state": _build_state,
            "wizard": _build_wizard,
            "heard": _build_heard,
        },
    )

    service_manager.RegisterApplication(
        app.get_path(),
        {},
        reply_handler=lambda: logging.info("GATT Application Registered"),
        error_handler=lambda e: _quit_with_error(f"GATT registration error: {e}"),
    )
    ad_manager.RegisterAdvertisement(
        ad.get_path(),
        {},
        reply_handler=lambda: logging.info("BLE Advertising Active"),
        error_handler=lambda e: _quit_with_error(f"Advertisement registration error: {e}"),
    )

    def _on_device_props_changed(iface, changed, invalidated, path=None):
        if iface == "org.bluez.Device1" and "Connected" in changed:
            connected = bool(changed["Connected"])
            logging.info("BLE device connected=%s (%s)", connected, path)
            if not connected:
                if tx_characteristic:
                    tx_characteristic.notifying = False
                try:
                    ad_manager.RegisterAdvertisement(
                        ad.get_path(),
                        {},
                        reply_handler=lambda: logging.info("BLE Advertising Re-activated"),
                        error_handler=lambda e: logging.warning("Re-advertise notice: %s", e),
                    )
                except Exception as exc:
                    logging.warning("Re-advertise exception: %s", exc)

    bus.add_signal_receiver(
        _on_device_props_changed,
        dbus_interface=DBUS_PROP_IFACE,
        signal_name="PropertiesChanged",
        path_keyword="path",
    )

    threading.Thread(target=rtl_433_worker, daemon=True).start()
    GLib.timeout_add_seconds(int(tuning.HEARTBEAT_S), _heartbeat_tick)
    logging.info("Daemon ready (build=%s)", engine.build_id)
    mainloop.run()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
