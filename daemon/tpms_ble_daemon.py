#!/usr/bin/env python3
import os, sys, time, json, math, random, logging, threading, copy
import dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib

try:
    from tpms_config import ConfigError, ConfigStore, default_config, validate_config
    from tpms_protocol import (
        CommandFramer,
        IdempotencyCache,
        ProtocolError,
        decode_command,
        encode_message,
        error_response,
        is_read_only_command,
        parse_legacy_command,
        success_response,
    )
    from tpms_transport import NotificationSender, TransportBusy
    from tpms_security import SecurityController
except ImportError:
    from daemon.tpms_config import ConfigError, ConfigStore, default_config, validate_config
    from daemon.tpms_protocol import (
        CommandFramer,
        IdempotencyCache,
        ProtocolError,
        decode_command,
        encode_message,
        error_response,
        is_read_only_command,
        parse_legacy_command,
        success_response,
    )
    from daemon.tpms_transport import NotificationSender, TransportBusy
    from daemon.tpms_security import SecurityController

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
MOCK_MODE = True
BOOT_DIR = "/boot/firmware" if os.path.exists("/boot/firmware") else "/boot"
CONFIG_FILE = os.path.join(BOOT_DIR, "tpms_config.json")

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
APP_STATE = "MONITOR"
SYSTEM_MODE = "HIGHWAY"
sdr_healthy = True if MOCK_MODE else False
config_data = {}
tires = {}
wizard_target_profile = ""
wizard_step_idx = 0
wizard_bonded = {}
tx_characteristic = None
notification_sender = None
idempotency_cache = IdempotencyCache()
security_controller = None

DEFAULT_CONFIG = default_config()
config_store = None
config_status = "unknown"
config_save_status = "ok"
config_save_message = ""
config_revision = 0

def load_config():
    global config_data, config_store, config_status, config_save_status, config_save_message
    if config_store is None:
        config_store = ConfigStore()
    config_save_status = "ok"
    config_save_message = ""
    result = config_store.load()
    if result.status in {"corrupt", "invalid", "unsupported_schema"}:
        try:
            preserved = config_store.preserve_damaged(result.status)
            logging.error("Config %s: %s; preserved at %s", result.status, result.message, preserved)
        except OSError as error:
            logging.error("Config %s: %s; preservation failed: %s", result.status, result.message, error)
    elif result.status == "io_error":
        logging.error("Config %s: %s", result.status, result.message)
    elif result.status == "missing":
        try:
            config_store.ensure_initialized()
            logging.info("Initialized default config at %s", config_store.path)
            result = config_store.load()
        except (ConfigError, OSError) as error:
            config_save_status = "save_failed"
            config_save_message = str(error)
            logging.error("Config initialization failed: %s", error)
    config_data = result.config
    config_status = result.status
    reset_tire_data()
    logging.info("Loaded config: Active=%s status=%s", config_data.get("active_profile"), config_status)
    return True

def persist_config():
    global config_store, config_status, config_save_status, config_save_message, config_revision
    if config_store is None:
        config_store = ConfigStore()
    try:
        config_store.save(config_data)
        config_revision += 1
        config_status = "ok"
        config_save_status = "ok"
        config_save_message = ""
        logging.info("Config persisted to %s", config_store.path)
        return True
    except (ConfigError, OSError, TypeError, ValueError) as error:
        config_save_status = "save_failed"
        config_save_message = str(error)
        logging.error("Persist error: %s", error)
        return False

def get_active_profile():
    return config_data.get("profiles", {}).get(config_data.get("active_profile", ""), {})

def reset_tire_data():
    global tires
    prof = get_active_profile()
    wheels = prof.get("wheels", ["FL", "FR", "RR", "RL"])
    base_p = prof.get("thresholds", {}).get("target_psi", 35.0)
    sensors = prof.get("sensors", {})
    rev_sensors = {v: k for k, v in sensors.items()}
    now = time.time()
    tires = {}
    for w in wheels:
        tires[w] = {
            "psi": round(base_p + random.uniform(-0.3, 0.3), 1),
            "temp": 24,
            "sensor_id": rev_sensors.get(w, "UNPAIRED"),
            "rssi": -65,
            "battery": "OK",
            "last_seen": now
        }

class Characteristic(dbus.service.Object):
    def __init__(self, bus, index, uuid, flags, service):
        self.path = f"{service.path}/char{index}"
        self.bus, self.uuid, self.service, self.flags, self.notifying = bus, uuid, service, flags, False
        super().__init__(bus, self.path)
    def get_properties(self):
        return {GATT_CHRC_IFACE: {'Service': self.service.get_path(), 'UUID': self.uuid, 'Flags': self.flags}}
    def get_path(self): return dbus.ObjectPath(self.path)
    @dbus.service.method(DBUS_PROP_IFACE, in_signature='s', out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != GATT_CHRC_IFACE: raise dbus.exceptions.DBusException('org.freedesktop.DBus.Error.InvalidArgs')
        return self.get_properties()[GATT_CHRC_IFACE]

class UartTxCharacteristic(Characteristic):
    def __init__(self, bus, index, service):
        super().__init__(bus, index, UART_TX_UUID, ['notify', 'encrypt-notify'], service)
    @dbus.service.method(GATT_CHRC_IFACE)
    def StartNotify(self):
        # BlueZ calls this once for every phone that enables notifications.
        self.notifying = True
        sender = get_notification_sender()
        if sender is not None and sender.subscribe():
            logging.info("BLE client subscribed; streaming state")
        broadcast_telemetry()
    @dbus.service.method(GATT_CHRC_IFACE)
    def StopNotify(self):
        # BlueZ calls this only after the last subscriber has gone.
        self.notifying = False
        sender = get_notification_sender()
        if sender is not None:
            sender.unsubscribe()
    def emit_chunk(self, chunk):
        # Whether a chunk may be written is decided per message by
        # NotificationSender; dropping single chunks here would split lines.
        try:
            self.PropertiesChanged(GATT_CHRC_IFACE, {'Value': dbus.ByteArray(chunk)}, [])
        except Exception as error:
            logging.error("BLE send err: %s", error)
    def send_notification(self, text):
        enqueue_text(text, telemetry=False)
    @dbus.service.signal(DBUS_PROP_IFACE, signature='sa{sv}as')
    def PropertiesChanged(self, interface, changed, invalidated): pass

class UartRxCharacteristic(Characteristic):
    def __init__(self, bus, index, service):
        super().__init__(
            bus,
            index,
            UART_RX_UUID,
            ['write', 'write-without-response', 'encrypt-write'],
            service,
        )
        self.framers = {}
    @dbus.service.method(GATT_CHRC_IFACE, in_signature='aya{sv}')
    def WriteValue(self, value, options):
        device_path = options.get("device") if hasattr(options, "get") else None
        if security_controller is None or not security_controller.authorize_device(device_path):
            logging.warning("Rejected BLE write from an unpaired or unknown device")
            return
        try:
            framer = self.framers.setdefault(str(device_path), CommandFramer())
            handle_protocol_frame(bytes(value), framer)
        except Exception as error:
            logging.error("BLE cmd execution err: %s", error)

class UartService(dbus.service.Object):
    def __init__(self, bus, index):
        global tx_characteristic
        self.path, self.bus, self.uuid, self.primary = f"/org/bluez/service{index}", bus, UART_SVC_UUID, True
        self.characteristics = []
        super().__init__(bus, self.path)
        tx_characteristic = UartTxCharacteristic(bus, 0, self)
        self.characteristics.extend([tx_characteristic, UartRxCharacteristic(bus, 1, self)])
    def get_properties(self):
        return {GATT_SERVICE_IFACE: {'UUID': self.uuid, 'Primary': self.primary, 'Characteristics': dbus.Array([c.get_path() for c in self.characteristics], signature='o')}}
    def get_path(self): return dbus.ObjectPath(self.path)
    @dbus.service.method(DBUS_PROP_IFACE, in_signature='s', out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != GATT_SERVICE_IFACE: raise dbus.exceptions.DBusException('org.freedesktop.DBus.Error.InvalidArgs')
        return self.get_properties()[GATT_SERVICE_IFACE]

class BleApplication(dbus.service.Object):
    def __init__(self, bus):
        self.path, self.services = '/', [UartService(bus, 0)]
        super().__init__(bus, self.path)
    def get_path(self): return dbus.ObjectPath(self.path)
    @dbus.service.method(DBUS_OM_IFACE, out_signature='a{oa{sa{sv}}}')
    def GetManagedObjects(self):
        res = {}
        for s in self.services:
            res[s.get_path()] = s.get_properties()
            for c in s.characteristics: res[c.get_path()] = c.get_properties()
        return res

class BleAdvertisement(dbus.service.Object):
    def __init__(self, bus, index, clock=time.monotonic):
        self.path, self.bus, self.ad_type, self.service_uuids, self.local_name = f"/org/bluez/advertisement{index}", bus, "peripheral", [UART_SVC_UUID], "LC150-TPMS"
        self.clock = clock
        # Monotonic deadline of the current discoverable period, or None.
        self.discoverable_until = None
        super().__init__(bus, self.path)
    def get_path(self): return dbus.ObjectPath(self.path)
    def discoverable_seconds(self):
        """Whole seconds left in the discoverable period, or 0 when not discoverable."""
        if self.discoverable_until is None:
            return 0
        return max(0, int(math.ceil(self.discoverable_until - self.clock())))
    def get_properties(self):
        properties = {'Type': self.ad_type, 'ServiceUUIDs': dbus.Array(self.service_uuids, signature='s'), 'LocalName': dbus.String(self.local_name)}
        remaining = self.discoverable_seconds()
        if remaining > 0:
            # BlueZ adds the LE General Discoverable flag and clears it itself
            # when DiscoverableTimeout ends (src/advertising.c).
            properties['Discoverable'] = dbus.Boolean(True)
            properties['DiscoverableTimeout'] = dbus.UInt16(remaining)
        return {LE_ADVERTISEMENT_IFACE: properties}
    @dbus.service.method(DBUS_PROP_IFACE, in_signature='s', out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != LE_ADVERTISEMENT_IFACE: raise dbus.exceptions.DBusException('org.freedesktop.DBus.Error.InvalidArgs')
        return self.get_properties()[LE_ADVERTISEMENT_IFACE]
    @dbus.service.method(LE_ADVERTISEMENT_IFACE, in_signature='', out_signature='')
    def Release(self): pass


class AdvertisementController:
    """Owns the registration of the one LE advertisement.

    BlueZ reads LEAdvertisement1 properties when the advertisement is
    registered, so a change in discoverability is applied by unregistering the
    same object and registering it again. Both calls are asynchronous, so the
    control-socket thread that opens a pairing window never blocks on BlueZ.
    Before register() has run, set/clear only record the state.
    """

    def __init__(self, manager, advertisement):
        self.manager = manager
        self.advertisement = advertisement
        self.lock = threading.Lock()
        self.registered = False

    def register(self):
        with self.lock:
            self.registered = True
        self._register()

    def _register(self):
        self.manager.RegisterAdvertisement(
            self.advertisement.get_path(),
            {},
            reply_handler=lambda: logging.info("BLE Advertising Active"),
            error_handler=lambda error: logging.error(f"Ad Error: {error}"),
        )

    def _reregister(self):
        with self.lock:
            if not self.registered:
                return

        def unregistered(error=None):
            if error is not None:
                logging.warning("Advertisement unregister failed: %s", error)
            self._register()

        self.manager.UnregisterAdvertisement(
            self.advertisement.get_path(),
            reply_handler=unregistered,
            error_handler=unregistered,
        )

    def set_discoverable(self, seconds):
        self.advertisement.discoverable_until = self.advertisement.clock() + seconds
        self._reregister()

    def clear_discoverable(self):
        was_discoverable = self.advertisement.discoverable_seconds() > 0
        self.advertisement.discoverable_until = None
        if was_discoverable:
            self._reregister()

def _require_profile(profile_id):
    if not isinstance(profile_id, str) or profile_id not in config_data.get("profiles", {}):
        raise ProtocolError("PROFILE_NOT_FOUND", f"profile not found: {profile_id}")
    return profile_id


def _validated_candidate(candidate):
    try:
        return validate_config(candidate)
    except ConfigError as error:
        raise ProtocolError("INVALID_PAYLOAD", str(error)) from error


def _set_system_mode(mode):
    global SYSTEM_MODE
    SYSTEM_MODE = mode


def _set_app_state(state):
    global APP_STATE
    APP_STATE = state


def _set_wizard_state(profile_id, step, bonded, app_state):
    global wizard_target_profile, wizard_step_idx, wizard_bonded, APP_STATE
    wizard_target_profile = profile_id
    wizard_step_idx = step
    wizard_bonded = dict(bonded)
    APP_STATE = app_state


def _reset_tires_if_active(profile_id):
    if config_data.get("active_profile") == profile_id:
        reset_tire_data()


def _apply_mode(mode, pressures):
    global SYSTEM_MODE
    SYSTEM_MODE = mode
    for wheel, psi in pressures.items():
        if wheel in tires:
            tires[wheel]["psi"] = psi


def _run_effects(effects):
    for function, args in effects:
        function(*args)


def _apply_command(command, payload):
    global config_data
    if command == "ping":
        return {"pong": True}, False, []

    if command == "profile.select":
        profile_id = _require_profile(payload.get("id"))
        config_data["active_profile"] = profile_id
        return {"active_profile": profile_id}, True, [
            (_set_system_mode, ("HIGHWAY",)),
            (reset_tire_data, ()),
        ]

    if command == "profile.create":
        profile_id = payload.get("id")
        if not isinstance(profile_id, str) or not profile_id:
            raise ProtocolError("INVALID_PAYLOAD", "profile.create requires an id")
        if profile_id in config_data.get("profiles", {}):
            raise ProtocolError("PROFILE_EXISTS", f"profile already exists: {profile_id}")
        candidate = copy.deepcopy(config_data)
        candidate["profiles"][profile_id] = copy.deepcopy(payload)
        candidate["active_profile"] = profile_id
        config_data = _validated_candidate(candidate)
        return {"id": profile_id}, True, [(reset_tire_data, ())]

    if command == "profile.delete":
        profile_id = _require_profile(payload.get("id"))
        profiles = config_data.get("profiles", {})
        if len(profiles) <= 1:
            raise ProtocolError("LAST_PROFILE", "cannot delete the last profile")
        del profiles[profile_id]
        if config_data.get("active_profile") == profile_id:
            config_data["active_profile"] = next(iter(profiles))
        return {"id": profile_id}, True, [(reset_tire_data, ())]

    if command == "profile.thresholds":
        profile_id = _require_profile(payload.get("id", config_data.get("active_profile")))
        thresholds = payload.get("thresholds")
        if not isinstance(thresholds, dict):
            raise ProtocolError("INVALID_PAYLOAD", "thresholds must be an object")
        candidate = copy.deepcopy(config_data)
        candidate["profiles"][profile_id]["thresholds"].update(copy.deepcopy(thresholds))
        config_data = _validated_candidate(candidate)
        return {"id": profile_id}, True, []

    if command == "profile.rotate":
        profile_id = _require_profile(payload.get("id", config_data.get("active_profile")))
        swap_map = payload.get("swap_map")
        if not isinstance(swap_map, dict) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in swap_map.items()
        ):
            raise ProtocolError("INVALID_PAYLOAD", "swap_map must map wheel names to wheel names")
        candidate = copy.deepcopy(config_data)
        old_sensors = candidate["profiles"][profile_id].get("sensors", {})
        candidate["profiles"][profile_id]["sensors"] = {
            sensor_id: swap_map.get(position, position) for sensor_id, position in old_sensors.items()
        }
        config_data = _validated_candidate(candidate)
        return {"id": profile_id}, True, [(_reset_tires_if_active, (profile_id,))]

    if command == "profile.bind":
        profile_id = _require_profile(payload.get("id", config_data.get("active_profile")))
        wheel = payload.get("wheel")
        sensor_id = payload.get("sensor_id")
        if not isinstance(wheel, str) or not isinstance(sensor_id, str):
            raise ProtocolError("INVALID_PAYLOAD", "wheel and sensor_id are required")
        sensor_id = sensor_id.upper().strip()
        candidate = copy.deepcopy(config_data)
        sensors = candidate["profiles"][profile_id].get("sensors", {})
        candidate["profiles"][profile_id]["sensors"] = {
            key: value for key, value in sensors.items() if value != wheel and key != sensor_id
        }
        candidate["profiles"][profile_id]["sensors"][sensor_id] = wheel
        config_data = _validated_candidate(candidate)
        return (
            {"id": profile_id, "wheel": wheel, "sensor_id": sensor_id},
            True,
            [(_reset_tires_if_active, (profile_id,))],
        )

    if command == "profile.wizard_start":
        profile_id = _require_profile(payload.get("id"))
        return {"id": profile_id}, False, [
            (_set_wizard_state, (profile_id, 0, {}, "WIZARD")),
        ]

    if command == "wizard.cancel":
        return {"state": "MONITOR"}, False, [(_set_app_state, ("MONITOR",))]

    if command == "wizard.simulate":
        if APP_STATE != "WIZARD" or wizard_target_profile not in config_data.get("profiles", {}):
            raise ProtocolError("WIZARD_INACTIVE", "pairing wizard is not active")
        profile = config_data["profiles"][wizard_target_profile]
        wheels = profile.get("wheels", [])
        if wizard_step_idx >= len(wheels):
            raise ProtocolError("WIZARD_COMPLETE", "pairing wizard is already complete")
        wheel = wheels[wizard_step_idx]
        while True:
            simulated_id = f"0{random.randint(10, 99)}D{random.randint(10, 99)}"
            if simulated_id not in wizard_bonded and simulated_id not in profile.get("sensors", {}):
                break
        bonded = dict(wizard_bonded)
        bonded[simulated_id] = wheel
        step = wizard_step_idx + 1
        completed = step >= len(wheels)
        effects = [
            (
                _set_wizard_state,
                (
                    wizard_target_profile,
                    step,
                    bonded,
                    "MONITOR" if completed else APP_STATE,
                ),
            )
        ]
        if completed:
            candidate = copy.deepcopy(config_data)
            candidate["profiles"][wizard_target_profile]["sensors"] = dict(bonded)
            config_data = _validated_candidate(candidate)
        return {
            "sensor_id": simulated_id,
            "wheel": wheel,
            "step": step,
            "total_steps": len(wheels),
            "completed": completed,
        }, completed, effects

    if command == "mode.toggle":
        profile = get_active_profile()
        new_mode = "HIGHWAY" if SYSTEM_MODE == "OFFROAD" else "OFFROAD"
        if new_mode == "OFFROAD" and not profile.get("thresholds", {}).get("offroad_enabled", False):
            raise ProtocolError("OFFROAD_DISABLED", "off-road mode is disabled for this profile")
        target = (
            18.0
            if new_mode == "OFFROAD"
            else profile.get("thresholds", {}).get("target_psi", 35.0)
        )
        pressures = {
            wheel: target + round(random.uniform(-0.3, 0.3), 1)
            for wheel in tires
            if wheel != "SP"
        }
        return {"mode": new_mode}, False, [(_apply_mode, (new_mode, pressures))]

    raise ProtocolError("UNKNOWN_COMMAND", f"unknown command: {command}")


def execute_command(command, payload, command_id=None):
    global config_data
    with state_lock:
        snapshot = copy.deepcopy(config_data)
        try:
            result, needs_save, effects = _apply_command(command, payload)
        except ProtocolError as error:
            config_data = snapshot
            response = error_response(command_id, error.code, error.message, config_revision, config_status)
        except Exception as error:
            config_data = snapshot
            logging.exception("Command failed: %s", error)
            response = error_response(command_id, "INTERNAL", "internal command error", config_revision, config_status)
        else:
            if needs_save and not persist_config():
                config_data = snapshot
                response = error_response(
                    command_id,
                    "SAVE_FAILED",
                    "configuration could not be saved",
                    config_revision,
                    config_status,
                )
            else:
                _run_effects(effects)
                response = success_response(command_id, result, config_revision, config_status)
    return response


def handle_incoming_command(cmd):
    """Compatibility entry point for baseline tests; BLE uses the protocol path."""
    try:
        command, payload = parse_legacy_command(cmd)
    except ProtocolError as error:
        return error_response(None, error.code, error.message, config_revision, config_status)
    response = execute_command(command, payload)
    broadcast_telemetry()
    return response


def _response_for_line(line, client_id):
    try:
        envelope = decode_command(line)
    except ProtocolError as error:
        return error_response(None, error.code, error.message, config_revision, config_status)
    try:
        fingerprint = IdempotencyCache.fingerprint(envelope.command, envelope.payload)
    except (TypeError, ValueError) as error:
        return error_response(
            envelope.id,
            "INVALID_PAYLOAD",
            f"payload cannot be encoded: {error}",
            config_revision,
            config_status,
        )
    if is_read_only_command(envelope.command):
        return execute_command(envelope.command, envelope.payload, envelope.id)
    cached = idempotency_cache.get(envelope.id, fingerprint, client_id=client_id)
    if cached == "conflict":
        return error_response(
            envelope.id,
            "ID_CONFLICT",
            "command id was already used with a different payload",
            config_revision,
            config_status,
        )
    if cached is not None:
        return cached
    response = execute_command(envelope.command, envelope.payload, envelope.id)
    if response.get("ok"):
        idempotency_cache.put(envelope.id, fingerprint, response, client_id=client_id)
    return response


def handle_protocol_frame(data, framer):
    try:
        lines = framer.feed(data)
    except ProtocolError as error:
        send_payload(error_response(None, error.code, error.message, config_revision, config_status), telemetry=False)
        return
    for error in framer.pop_errors():
        send_payload(error_response(None, error.code, error.message, config_revision, config_status), telemetry=False)
    for line in lines:
        try:
            response = _response_for_line(line, framer)
        except Exception as error:
            logging.exception("Command line failed: %s", error)
            response = error_response(
                None,
                "INTERNAL",
                "internal command error",
                config_revision,
                config_status,
            )
        try:
            send_payload(response, telemetry=False)
            broadcast_telemetry()
        except Exception as error:
            logging.exception("Response delivery failed: %s", error)


def start_notification_sender():
    """Create the single notification sender. main() calls this once, after the
    TX characteristic exists and before any thread can send."""
    global notification_sender
    if notification_sender is not None:
        raise RuntimeError("notification sender already started")
    if tx_characteristic is None:
        raise RuntimeError("TX characteristic is not registered")
    notification_sender = NotificationSender(tx_characteristic.emit_chunk)
    return notification_sender


def get_notification_sender():
    return notification_sender


def send_payload(payload, telemetry):
    sender = get_notification_sender()
    if sender is None:
        return
    try:
        sender.enqueue(encode_message(payload), telemetry=telemetry)
    except (TransportBusy, TypeError, ValueError) as error:
        logging.error("Notification enqueue failed: %s", error)


def enqueue_text(text, telemetry=False):
    sender = get_notification_sender()
    if sender is None:
        return
    data = (text if text.endswith("\n") else text + "\n").encode("utf-8")
    try:
        sender.enqueue(data, telemetry=telemetry)
    except (TransportBusy, TypeError) as error:
        logging.error("Notification enqueue failed: %s", error)

def broadcast_telemetry():
    if not tx_characteristic: return
    with state_lock:
        prof = get_active_profile()
        p_list = []
        for k, v in config_data.get("profiles", {}).items():
            p_list.append({
                "id": k,
                "name": v.get("name", k),
                "layout": v.get("layout", "4W"),
                "asset": v.get("asset", "lc150_2015"),
                "wheels": v.get("wheels", []),
                "sensors": v.get("sensors", {}),
                "thresholds": v.get("thresholds", {})
            })

        tires_out = {}
        now = time.time()
        for w, d in tires.items():
            tires_out[w] = {
                "psi": round(d["psi"], 1),
                "temp": d["temp"],
                "sensor_id": d["sensor_id"],
                "battery": d["battery"],
                "rssi": d["rssi"],
                "last_seen_sec": int(now - d["last_seen"])
            }

        if APP_STATE == "WIZARD":
            w_prof = config_data.get("profiles", {}).get(wizard_target_profile, {})
            wheels = w_prof.get("wheels", [])
            payload = {
                "state": "WIZARD",
                "config_status": config_status,
                "config_save_status": config_save_status,
                "config_revision": config_revision,
                "wizard_profile_id": wizard_target_profile,
                "wizard_profile_name": w_prof.get("name", "Vehicle"),
                "step": wheels[wizard_step_idx] if wizard_step_idx < len(wheels) else "DONE",
                "step_num": wizard_step_idx + 1,
                "total_steps": len(wheels),
                "asset": w_prof.get("asset", "lc150_2015"),
                "layout": w_prof.get("layout", "5W")
            }
        else:
            payload = {
                "state": "MONITOR",
                "config_status": config_status,
                "config_save_status": config_save_status,
                "config_revision": config_revision,
                "mode": SYSTEM_MODE,
                "active_profile": config_data.get("active_profile"),
                "name": prof.get("name", "Vehicle"),
                "asset": prof.get("asset", "lc150_2015"),
                "layout": prof.get("layout", "5W"),
                "wheels": prof.get("wheels", ["FL", "FR", "RR", "RL"]),
                "thresholds": prof.get("thresholds", {}),
                "profiles": p_list,
                "tires": tires_out
            }
    send_payload(payload, telemetry=True)

def mock_telemetry_loop():
    while True:
        time.sleep(2.0)
        with state_lock:
            if APP_STATE == "MONITOR":
                for w in tires:
                    tires[w]["psi"] = round(tires[w]["psi"] + random.uniform(-0.1, 0.1), 1)
        broadcast_telemetry()

def main():
    global security_controller
    load_config()
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    # dbus-python documents this as required before a second thread starts.
    dbus.mainloop.glib.threads_init()
    bus = dbus.SystemBus()
    adapter_path = "/org/bluez/hci0"
    adapter_props = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), DBUS_PROP_IFACE)
    adapter_props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True))

    service_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), GATT_MANAGER_IFACE)
    ad_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), LE_ADVERTISING_MANAGER_IFACE)
    app, ad = BleApplication(bus), BleAdvertisement(bus, 0)
    advertising = AdvertisementController(ad_manager, ad)

    security_controller = SecurityController.from_bus(
        bus,
        adapter_path,
        os.environ.get("TPMS_CONTROL_SOCKET", "/run/lc150-tpms/control.sock"),
        advertising=advertising,
    )
    security_controller.start()
    logging.info("BLE pairing is closed; use the local pairing command to open a window")

    start_notification_sender()
    service_manager.RegisterApplication(app.get_path(), {}, reply_handler=lambda: None, error_handler=lambda e: logging.error(f"GATT Error: {e}"))
    advertising.register()

    threading.Thread(target=mock_telemetry_loop, daemon=True).start()
    logging.info("Daemon ready with profile-quarantined sensor allowlist")
    GLib.MainLoop().run()

if __name__ == "__main__": main()
