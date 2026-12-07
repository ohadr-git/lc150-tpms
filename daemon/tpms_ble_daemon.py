#!/usr/bin/env python3
import os, sys, time, json, logging, threading, copy
import dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib

try:
    from tpms_config import ConfigError, ConfigStore, default_config, validate_config
    from tpms_protocol import (
        CommandFramer,
        IdempotencyCache,
        PROTOCOL_VERSION,
        ProtocolError,
        decode_command,
        encode_message,
        error_response,
        parse_legacy_command,
        success_response,
    )
    from tpms_transport import NotificationSender, TransportBusy
    from tpms_tuning import TELEMETRY_INTERVAL_SEC
    from tpms_security import SecurityController
    from tpms_receiver import NoneReceiver, ReplayFixture, ReplayReceiver, SimulatedReceiver
    from tpms_wizard import FirstUnassignedPolicy, PairingWizard
    from tpms_state import (
        apply_reading,
        new_tire_state,
        new_tires_for_profile,
        snapshot_tires,
        stale_after_seconds,
    )
except ImportError:
    from daemon.tpms_config import ConfigError, ConfigStore, default_config, validate_config
    from daemon.tpms_protocol import (
        CommandFramer,
        IdempotencyCache,
        PROTOCOL_VERSION,
        ProtocolError,
        decode_command,
        encode_message,
        error_response,
        parse_legacy_command,
        success_response,
    )
    from daemon.tpms_transport import NotificationSender, TransportBusy
    from daemon.tpms_tuning import TELEMETRY_INTERVAL_SEC
    from daemon.tpms_security import SecurityController
    from daemon.tpms_receiver import NoneReceiver, ReplayFixture, ReplayReceiver, SimulatedReceiver
    from daemon.tpms_wizard import FirstUnassignedPolicy, PairingWizard
    from daemon.tpms_state import (
        apply_reading,
        new_tire_state,
        new_tires_for_profile,
        snapshot_tires,
        stale_after_seconds,
    )

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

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
config_data = {}
tires = {}
wizard = None
wizard_error = None
tx_characteristic = None
notification_sender = None
idempotency_cache = IdempotencyCache()
security_controller = None
receiver_source = "none"
receiver_status = "not_configured"
receiver = None
receiver_thread = None

DEFAULT_CONFIG = default_config()
config_store = None
config_status = "unknown"
config_revision = 0

def load_config():
    global config_data, config_store, config_status
    if config_store is None:
        config_store = ConfigStore()
    result = config_store.load()
    if result.status in {"corrupt", "invalid", "unsupported_schema"}:
        try:
            preserved = config_store.preserve_damaged(result.status)
            logging.error("Config %s: %s; preserved at %s", result.status, result.message, preserved)
        except OSError as error:
            logging.error("Config %s: %s; preservation failed: %s", result.status, result.message, error)
    elif result.status == "missing":
        try:
            config_store.ensure_initialized()
            logging.info("Initialized default config at %s", config_store.path)
        except (ConfigError, OSError) as error:
            logging.error("Config initialization failed: %s", error)
    config_data = result.config
    config_status = result.status
    reset_readings()
    logging.info("Loaded config: Active=%s status=%s", config_data.get("active_profile"), config_status)
    return True

def persist_config():
    global config_store, config_status, config_revision
    if config_store is None:
        config_store = ConfigStore()
    try:
        config_store.save(config_data)
        config_revision += 1
        config_status = "ok"
        logging.info("Config persisted to %s", config_store.path)
        return True
    except (ConfigError, OSError) as error:
        config_status = "save_failed"
        logging.error("Persist error: %s", error)
        return False

def get_active_profile():
    return config_data.get("profiles", {}).get(config_data.get("active_profile", ""), {})

def reset_readings():
    """Clear readings for the active profile; every source starts at NO_DATA."""
    global tires
    tires = new_tires_for_profile(config_data)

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
    def __init__(self, bus, index):
        self.path, self.bus, self.ad_type, self.service_uuids, self.local_name = f"/org/bluez/advertisement{index}", bus, "peripheral", [UART_SVC_UUID], "LC150-TPMS"
        super().__init__(bus, self.path)
    def get_path(self): return dbus.ObjectPath(self.path)
    def get_properties(self):
        return {LE_ADVERTISEMENT_IFACE: {'Type': self.ad_type, 'ServiceUUIDs': dbus.Array(self.service_uuids, signature='s'), 'LocalName': dbus.String(self.local_name)}}
    @dbus.service.method(DBUS_PROP_IFACE, in_signature='s', out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != LE_ADVERTISEMENT_IFACE: raise dbus.exceptions.DBusException('org.freedesktop.DBus.Error.InvalidArgs')
        return self.get_properties()[LE_ADVERTISEMENT_IFACE]
    @dbus.service.method(LE_ADVERTISEMENT_IFACE, in_signature='', out_signature='')
    def Release(self): pass

def _require_profile(profile_id):
    if not isinstance(profile_id, str) or profile_id not in config_data.get("profiles", {}):
        raise ProtocolError("PROFILE_NOT_FOUND", f"profile not found: {profile_id}")
    return profile_id


def _validated_candidate(candidate):
    try:
        return validate_config(candidate)
    except ConfigError as error:
        raise ProtocolError("INVALID_PAYLOAD", str(error)) from error


def _apply_command(command, payload):
    global APP_STATE, SYSTEM_MODE, wizard, wizard_error, config_data
    if command == "ping":
        return {"pong": True}, False

    if command == "hello":
        return {"protocol": PROTOCOL_VERSION, "source": receiver_source}, False

    if command == "profile.select":
        profile_id = _require_profile(payload.get("id"))
        config_data["active_profile"] = profile_id
        SYSTEM_MODE = "HIGHWAY"
        reset_readings()
        return {"active_profile": profile_id}, True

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
        reset_readings()
        return {"id": profile_id}, True

    if command == "profile.delete":
        profile_id = _require_profile(payload.get("id"))
        profiles = config_data.get("profiles", {})
        if len(profiles) <= 1:
            raise ProtocolError("LAST_PROFILE", "cannot delete the last profile")
        del profiles[profile_id]
        if config_data.get("active_profile") == profile_id:
            config_data["active_profile"] = next(iter(profiles))
        reset_readings()
        return {"id": profile_id}, True

    if command == "profile.thresholds":
        profile_id = _require_profile(payload.get("id", config_data.get("active_profile")))
        thresholds = payload.get("thresholds")
        if not isinstance(thresholds, dict):
            raise ProtocolError("INVALID_PAYLOAD", "thresholds must be an object")
        candidate = copy.deepcopy(config_data)
        candidate["profiles"][profile_id]["thresholds"].update(copy.deepcopy(thresholds))
        config_data = _validated_candidate(candidate)
        return {"id": profile_id}, True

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
        if profile_id == config_data.get("active_profile"):
            reset_readings()
        return {"id": profile_id}, True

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
        if profile_id == config_data.get("active_profile"):
            reset_readings()
        return {"id": profile_id, "wheel": wheel, "sensor_id": sensor_id}, True

    if command == "profile.wizard_start":
        profile_id = _require_profile(payload.get("id"))
        profile = config_data["profiles"][profile_id]
        known_ids = {
            sensor_id
            for other in config_data.get("profiles", {}).values()
            for sensor_id in other.get("sensors", {})
        }
        wizard = PairingWizard(
            profile_id,
            profile.get("wheels", []),
            known_ids,
            make_learn_policy(),
        )
        APP_STATE = "WIZARD"
        return {"id": profile_id, "policy": wizard.policy.name}, False

    if command == "wizard.cancel":
        wizard = None
        APP_STATE = "MONITOR"
        return {"state": APP_STATE}, False

    if command == "wizard.request_detect":
        if APP_STATE != "WIZARD" or wizard is None:
            raise ProtocolError("WIZARD_INACTIVE", "pairing wizard is not active")
        if not getattr(receiver, "supports_learn_request", False):
            raise ProtocolError("NOT_SUPPORTED", "this receiver cannot generate a detect frame")
        receiver.request_learn()
        return {"requested": True}, False

    if command == "mode.toggle":
        profile = get_active_profile()
        new_mode = "HIGHWAY" if SYSTEM_MODE == "OFFROAD" else "OFFROAD"
        if new_mode == "OFFROAD" and not profile.get("thresholds", {}).get("offroad_enabled", False):
            raise ProtocolError("OFFROAD_DISABLED", "off-road mode is disabled for this profile")
        SYSTEM_MODE = new_mode
        return {"mode": SYSTEM_MODE}, False

    raise ProtocolError("UNKNOWN_COMMAND", f"unknown command: {command}")


def execute_command(command, payload, command_id=None):
    global config_data
    with state_lock:
        snapshot = copy.deepcopy(config_data)
        try:
            result, needs_save = _apply_command(command, payload)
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
                response = success_response(command_id, result, config_revision, config_status)
    broadcast_telemetry()
    return response


def handle_incoming_command(cmd):
    """Compatibility entry point for baseline tests; BLE uses the protocol path."""
    try:
        command, payload = parse_legacy_command(cmd)
    except ProtocolError as error:
        return error_response(None, error.code, error.message, config_revision, config_status)
    return execute_command(command, payload)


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
            envelope = decode_command(line)
        except ProtocolError as error:
            send_payload(
                error_response(None, error.code, error.message, config_revision, config_status),
                telemetry=False,
            )
            continue
        fingerprint = IdempotencyCache.fingerprint(envelope.command, envelope.payload)
        cached = idempotency_cache.get(envelope.id, fingerprint)
        if cached == "conflict":
            response = error_response(
                envelope.id,
                "ID_CONFLICT",
                "command id was already used with a different payload",
                config_revision,
                config_status,
            )
        elif cached is not None:
            response = cached
        else:
            response = execute_command(envelope.command, envelope.payload, envelope.id)
            if response.get("ok"):
                idempotency_cache.put(envelope.id, fingerprint, response)
        send_payload(response, telemetry=False)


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

def configure_receiver(source=None, replay_file=None):
    global receiver_source, receiver_status, receiver
    source = source or os.environ.get("TPMS_RECEIVER", "none")
    if source not in {"none", "simulated", "replay"}:
        raise ValueError(f"unknown receiver source: {source}")
    if receiver is not None:
        receiver.stop()
    receiver_source = source
    if source == "none":
        receiver = NoneReceiver()
        receiver_status = "not_configured"
    # MOCK-SDR:dev-receiver-selection
    elif source == "simulated":
        receiver = SimulatedReceiver(lambda: config_data, lambda: SYSTEM_MODE)
        receiver_status = "running"
    else:
        fixture_path = replay_file or os.environ.get("TPMS_REPLAY_FILE")
        if not fixture_path:
            raise ValueError("TPMS_REPLAY_FILE is required for replay")
        receiver = ReplayReceiver(ReplayFixture.load(fixture_path))
        receiver_status = "loaded"
    reset_readings()
    return receiver


def make_learn_policy():
    """Return the pairing policy for the active receiver source.

    Only simulated and replayed input have a policy today. A live receiver
    must supply its own policy before the wizard can be used with it.
    """
    # MOCK-SDR:learn-policy-selection
    return FirstUnassignedPolicy()


def _offer_to_wizard(reading):
    """Feed a reading to an active wizard; persist when it completes.

    Caller holds state_lock.
    """
    global APP_STATE, wizard, wizard_error, config_data
    if APP_STATE != "WIZARD" or wizard is None:
        return
    if wizard.offer(reading) is None or not wizard.completed:
        return
    snapshot = copy.deepcopy(config_data)
    try:
        config_data["profiles"][wizard.profile_id]["sensors"] = wizard.result_sensors()
        config_data = validate_config(config_data)
    except (ConfigError, KeyError) as error:
        config_data = snapshot
        wizard_error = f"INVALID_RESULT: {error}"
        logging.error("Wizard result rejected: %s", error)
    else:
        if persist_config():
            wizard_error = None
            if wizard.profile_id == config_data.get("active_profile"):
                reset_readings()
        else:
            config_data = snapshot
            wizard_error = "SAVE_FAILED"
    wizard = None
    APP_STATE = "MONITOR"


def on_receiver_reading(reading):
    with state_lock:
        _offer_to_wizard(reading)
        applied = apply_reading(
            tires,
            config_data,
            reading.get("sensor_id"),
            reading.get("psi"),
            reading.get("temp_c"),
            reading.get("rssi"),
            reading.get("battery"),
            time.time(),
            time.monotonic(),
        )
        if not applied:
            logging.debug("Ignored reading from unknown or invalid sensor")
    broadcast_telemetry()


def receiver_loop():
    global receiver_status
    current = receiver
    if current is None:
        return
    try:
        current.run(on_receiver_reading)
    except Exception as error:
        receiver_status = "fault"
        logging.exception("Receiver failed: %s", error)
        return
    receiver_status = current.health


def broadcast_telemetry():
    if not tx_characteristic: return
    sender = get_notification_sender()
    if sender is None or not sender.subscribed:
        # No subscriber: skip building a payload that the sender would refuse.
        return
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

        tires_out = snapshot_tires(
            tires,
            config_data,
            SYSTEM_MODE,
            receiver_source,
            receiver.health if receiver is not None else receiver_status,
            time.time(),
            time.monotonic(),
            stale_after_seconds(config_data),
        )

        if APP_STATE == "WIZARD" and wizard is not None:
            w_prof = config_data.get("profiles", {}).get(wizard.profile_id, {})
            payload = {
                "state": "WIZARD",
                "config_status": config_status,
                "config_revision": config_revision,
                "source": receiver_source,
                "receiver_status": receiver.health if receiver is not None else receiver_status,
                "wizard_profile_id": wizard.profile_id,
                "wizard_profile_name": w_prof.get("name", "Vehicle"),
                "wizard_policy": wizard.policy.name,
                "detect_supported": bool(getattr(receiver, "supports_learn_request", False)),
                "step": wizard.current_wheel or "DONE",
                "step_num": wizard.step + 1,
                "total_steps": len(wizard.wheels),
                "asset": w_prof.get("asset", "lc150_2015"),
                "layout": w_prof.get("layout", "5W")
            }
        else:
            payload = {
                "state": "MONITOR",
                "config_status": config_status,
                "config_revision": config_revision,
                "source": receiver_source,
                "simulated": receiver_source == "simulated",
                "wizard_error": wizard_error,
                "receiver_status": receiver.health if receiver is not None else receiver_status,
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

def telemetry_loop(stop_event=None, interval=TELEMETRY_INTERVAL_SEC):
    """Broadcast state periodically so stale and no-data transitions reach clients."""
    stop_event = stop_event or threading.Event()
    while not stop_event.wait(interval):
        try:
            broadcast_telemetry()
        except Exception as error:
            logging.error("Telemetry broadcast failed: %s", error)


def main():
    global security_controller, receiver_thread
    load_config()
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    # dbus-python documents this as required before a second thread starts.
    dbus.mainloop.glib.threads_init()
    bus = dbus.SystemBus()
    adapter_path = "/org/bluez/hci0"
    adapter_props = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), DBUS_PROP_IFACE)
    adapter_props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True))

    security_controller = SecurityController.from_bus(
        bus,
        adapter_path,
        os.environ.get("TPMS_CONTROL_SOCKET", "/run/lc150-tpms/control.sock"),
    )
    security_controller.start()
    logging.info("BLE pairing is closed; use the local pairing command to open a window")

    configure_receiver()
    receiver_thread = threading.Thread(target=receiver_loop, name="tpms-receiver", daemon=True)
    receiver_thread.start()

    service_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), GATT_MANAGER_IFACE)
    ad_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), LE_ADVERTISING_MANAGER_IFACE)
    app, ad = BleApplication(bus), BleAdvertisement(bus, 0)
    start_notification_sender()
    service_manager.RegisterApplication(app.get_path(), {}, reply_handler=lambda: None, error_handler=lambda e: logging.error(f"GATT Error: {e}"))
    ad_manager.RegisterAdvertisement(ad.get_path(), {}, reply_handler=lambda: logging.info("BLE Advertising Active"), error_handler=lambda e: logging.error(f"Ad Error: {e}"))

    threading.Thread(target=telemetry_loop, name="tpms-telemetry", daemon=True).start()
    logging.info("Daemon ready; receiver source=%s", receiver_source)
    GLib.MainLoop().run()

if __name__ == "__main__": main()
