#!/usr/bin/env python3
import os, sys, time, json, math, logging, threading, copy
import dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib

try:
    from tpms_config import ConfigError, ConfigStore, default_config, known_thresholds, validate_config
    from tpms_protocol import (
        CommandFramer,
        IdempotencyCache,
        PROTOCOL_VERSION,
        ProtocolError,
        bounded_text,
        decode_command,
        encode_notification,
        error_response,
        is_read_only_command,
        parse_legacy_command,
        success_response,
    )
    from tpms_transport import NotificationSender, TransportBusy
    from tpms_tuning import TELEMETRY_INTERVAL_SEC
    from tpms_security import SecurityController
    from tpms_receiver import LiveReceiver, NoneReceiver, ReplayFixture, ReplayReceiver, SimulatedReceiver
    from tpms_wizard import FirstUnassignedPolicy, LiveLearnPolicy, PairingWizard
    from tpms_state import (
        apply_reading,
        new_tire_state,
        new_tires_for_profile,
        snapshot_tires,
        stale_after_seconds,
    )
except ImportError:
    from daemon.tpms_config import ConfigError, ConfigStore, default_config, known_thresholds, validate_config
    from daemon.tpms_protocol import (
        CommandFramer,
        IdempotencyCache,
        PROTOCOL_VERSION,
        ProtocolError,
        bounded_text,
        decode_command,
        encode_notification,
        error_response,
        is_read_only_command,
        parse_legacy_command,
        success_response,
    )
    from daemon.tpms_transport import NotificationSender, TransportBusy
    from daemon.tpms_tuning import TELEMETRY_INTERVAL_SEC
    from daemon.tpms_security import SecurityController
    from daemon.tpms_receiver import LiveReceiver, NoneReceiver, ReplayFixture, ReplayReceiver, SimulatedReceiver
    from daemon.tpms_wizard import FirstUnassignedPolicy, LiveLearnPolicy, PairingWizard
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
# The one adapter the daemon registers with. The bench Pi has a single built-in
# controller; a second adapter would need this to become configuration.
BLUEZ_ADAPTER_PATH = "/org/bluez/hci0"
ADAPTER_IFACE      = "org.bluez.Adapter1"
GATT_MANAGER_IFACE = "org.bluez.GattManager1"
DBUS_OM_IFACE      = "org.freedesktop.DBus.ObjectManager"
DBUS_PROP_IFACE    = "org.freedesktop.DBus.Properties"
GATT_SERVICE_IFACE = "org.bluez.GattService1"
GATT_CHRC_IFACE    = "org.bluez.GattCharacteristic1"
LE_ADVERTISING_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
LE_ADVERTISEMENT_IFACE       = "org.bluez.LEAdvertisement1"

state_lock = threading.RLock()
APP_STATE = "MONITOR"
SYSTEM_MODE = "HIGHWAY"
config_data = {}
tires = {}
wizard = None
wizard_error = None
# Advances on every wizard start, cancel and result so a client can tell a
# new error from one it has already shown.
wizard_error_seq = 0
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
    reset_readings()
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
    def __init__(self, bus, index, clock=time.monotonic, on_release=None):
        self.path, self.bus, self.ad_type, self.service_uuids, self.local_name = f"/org/bluez/advertisement{index}", bus, "peripheral", [UART_SVC_UUID], "LC150-TPMS"
        self.clock = clock
        # Called with a reason when BlueZ releases the advertisement, which
        # leaves the Pi no longer advertising.
        self.on_release = on_release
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
    def Release(self):
        if self.on_release is not None:
            self.on_release("BlueZ released the advertisement")
        else:
            logging.error("BlueZ released the advertisement")


class AdvertisementController:
    """Owns the registration of the one LE advertisement.

    BlueZ reads LEAdvertisement1 properties when the advertisement is
    registered, so a change in discoverability is applied by unregistering the
    same object and registering it again. Both calls are asynchronous, so the
    control-socket thread that opens a pairing window never blocks on BlueZ.
    Before register() has run, set/clear only record the state.
    """

    def __init__(self, manager, advertisement, on_error=None):
        self.manager = manager
        self.advertisement = advertisement
        # Called with a reason when a registration fails, which leaves the Pi
        # not advertising at all. main() passes a function that stops the
        # daemon so systemd restarts it.
        self.on_error = on_error
        self.lock = threading.Lock()
        self.registered = False

    def register(self):
        with self.lock:
            self.registered = True
        self._register()

    def _registration_failed(self, error):
        reason = f"Ad Error: {error}"
        if self.on_error is not None:
            self.on_error(reason)
        else:
            logging.error(reason)

    def _register(self):
        self.manager.RegisterAdvertisement(
            self.advertisement.get_path(),
            {},
            reply_handler=lambda: logging.info("BLE Advertising Active"),
            error_handler=self._registration_failed,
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


def _set_wizard(wizard_object):
    global wizard
    wizard = wizard_object


def _set_wizard_error(message):
    global wizard_error, wizard_error_seq
    wizard_error = message
    wizard_error_seq += 1


def _reset_readings_if_active(profile_id):
    if config_data.get("active_profile") == profile_id:
        reset_readings()


def _run_effects(effects):
    for function, args in effects:
        function(*args)


def _leave_offroad_if_disabled():
    """Return to HIGHWAY when the active profile no longer allows off-road.

    Off-road mode suppresses highway pressure alerts, so it must never outlive
    the setting that permitted it. Caller holds state_lock.
    """
    if SYSTEM_MODE == "OFFROAD" and not get_active_profile().get("thresholds", {}).get("offroad_enabled", False):
        _set_system_mode("HIGHWAY")


def _wizard_advance(payload, confirm):
    """Apply one confirm/skip step to a copy of the active wizard.

    Returns (result, candidate_config, needs_save, effects). The caller
    installs candidate_config only when needs_save is true; runtime wizard
    state changes stay in effects so a failed save leaves the session intact.
    """
    if APP_STATE != "WIZARD" or wizard is None:
        raise ProtocolError("WIZARD_INACTIVE", "pairing wizard is not active")
    session = payload.get("session")
    expected_session = getattr(wizard, "session_id", None)
    if (
        not isinstance(session, str)
        or len(session) > 128
        or not isinstance(expected_session, str)
        or session != expected_session
    ):
        raise ProtocolError("STALE_SESSION", "wizard session is stale")
    step = payload.get("step")
    if isinstance(step, bool) or not isinstance(step, int):
        raise ProtocolError("INVALID_PAYLOAD", "step must be an integer")
    updated = copy.deepcopy(wizard)
    try:
        if confirm:
            sensor_id, wheel = updated.confirm(step)
        else:
            wheel = updated.skip(step)
            sensor_id = None
    except ValueError as error:
        message = str(error)
        if "stale" in message:
            code = "STALE_STEP"
        elif "no candidate" in message:
            code = "NO_CANDIDATE"
        else:
            code = "WIZARD_INACTIVE"
        raise ProtocolError(code, message) from error

    result = {"wheel": wheel, "step": updated.step, "completed": updated.completed}
    if confirm:
        result["sensor_id"] = sensor_id

    candidate_config = None
    needs_save = False
    if updated.completed and updated.result_sensors():
        candidate_config = copy.deepcopy(config_data)
        profile = candidate_config["profiles"][updated.profile_id]
        merged = dict(profile.get("sensors", {}))
        bound = updated.result_sensors()
        # Confirming a sensor replaces the old sensor on that wheel. Skipped
        # wheels are not in bound, so their saved sensors stay untouched.
        bound_wheels = set(bound.values())
        merged = {
            sensor_id: wheel for sensor_id, wheel in merged.items() if wheel not in bound_wheels
        }
        merged.update(bound)
        needs_save = merged != config_data["profiles"][updated.profile_id].get("sensors", {})
        profile["sensors"] = merged
        candidate_config = _validated_candidate(candidate_config)
        if not needs_save:
            candidate_config = None

    effects = [
        (_set_wizard, (None if updated.completed else updated,)),
        (_set_app_state, ("MONITOR" if updated.completed else "WIZARD",)),
    ]
    if updated.completed and updated.profile_id == config_data.get("active_profile"):
        effects.append((_reset_readings_if_active, (updated.profile_id,)))
    return result, candidate_config, needs_save, effects


def _apply_command(command, payload):
    """Validate a command and stage its change.

    Returns (result, needs_save, effects). Config changes are made on
    config_data and rolled back by the caller if the save fails. Runtime state
    (mode, readings, wizard, app state) is changed only through the returned
    effects, which the caller runs after a successful save.
    """
    global config_data
    if command == "ping":
        return {"pong": True}, False, []

    if command == "hello":
        return {
            "protocol": PROTOCOL_VERSION,
            "source": receiver_source,
            "telemetry_interval_ms": int(TELEMETRY_INTERVAL_SEC * 1000),
        }, False, []

    if command == "profile.list":
        profiles = [
            {"id": profile_id, "name": profile.get("name"), "layout": profile.get("layout")}
            for profile_id, profile in config_data.get("profiles", {}).items()
        ]
        return {"profiles": profiles, "active_profile": config_data.get("active_profile")}, False, []

    if command == "profile.get":
        profile_id = _require_profile(payload.get("id"))
        profile = config_data["profiles"][profile_id]
        return {
            "profile": {
                "id": profile_id,
                "name": profile.get("name"),
                "layout": profile.get("layout"),
                "asset": profile.get("asset"),
                "wheels": copy.deepcopy(profile.get("wheels", [])),
                "sensors": copy.deepcopy(profile.get("sensors", {})),
                "thresholds": known_thresholds(profile.get("thresholds")),
            }
        }, False, []

    if command == "profile.select":
        profile_id = _require_profile(payload.get("id"))
        config_data["active_profile"] = profile_id
        return {"active_profile": profile_id}, True, [
            (_set_system_mode, ("HIGHWAY",)),
            (reset_readings, ()),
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
        return {"id": profile_id}, True, [
            (_set_system_mode, ("HIGHWAY",)),
            (reset_readings, ()),
        ]

    if command == "profile.delete":
        profile_id = _require_profile(payload.get("id"))
        profiles = config_data.get("profiles", {})
        if len(profiles) <= 1:
            raise ProtocolError("LAST_PROFILE", "cannot delete the last profile")
        was_active = config_data.get("active_profile") == profile_id
        del profiles[profile_id]
        if was_active:
            config_data["active_profile"] = next(iter(profiles))
            return {"id": profile_id}, True, [
                (_set_system_mode, ("HIGHWAY",)),
                (reset_readings, ()),
            ]
        return {"id": profile_id}, True, []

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
        return {"id": profile_id}, True, [(_reset_readings_if_active, (profile_id,))]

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
            [(_reset_readings_if_active, (profile_id,))],
        )

    if command == "profile.wizard_start":
        profile_id = _require_profile(payload.get("id"))
        profile = config_data["profiles"][profile_id]
        known_ids = {
            sensor_id
            for other in config_data.get("profiles", {}).values()
            for sensor_id in other.get("sensors", {})
        }
        new_wizard = PairingWizard(
            profile_id,
            profile.get("wheels", []),
            known_ids,
            make_learn_policy(),
            existing_sensors=profile.get("sensors", {}),
        )
        return {"id": profile_id, "policy": new_wizard.policy.name, "session": new_wizard.session_id}, False, [
            (_set_wizard_error, (None,)),
            (_set_wizard, (new_wizard,)),
            (_set_app_state, ("WIZARD",)),
        ]

    if command == "wizard.cancel":
        return {"state": "MONITOR"}, False, [
            (_set_wizard_error, (None,)),
            (_set_wizard, (None,)),
            (_set_app_state, ("MONITOR",)),
        ]

    if command == "wizard.confirm":
        result, candidate_config, needs_save, effects = _wizard_advance(payload, True)
        if candidate_config is not None:
            config_data = candidate_config
        return result, needs_save, effects

    if command == "wizard.skip":
        result, candidate_config, needs_save, effects = _wizard_advance(payload, False)
        if candidate_config is not None:
            config_data = candidate_config
        return result, needs_save, effects

    if command == "wizard.request_detect":
        if APP_STATE != "WIZARD" or wizard is None:
            raise ProtocolError("WIZARD_INACTIVE", "pairing wizard is not active")
        if not getattr(receiver, "supports_learn_request", False):
            raise ProtocolError("NOT_SUPPORTED", "this receiver cannot generate a detect frame")
        return {"requested": True}, False, [(receiver.request_learn, ())]

    if command == "mode.toggle":
        profile = get_active_profile()
        new_mode = "HIGHWAY" if SYSTEM_MODE == "OFFROAD" else "OFFROAD"
        if new_mode == "OFFROAD" and not profile.get("thresholds", {}).get("offroad_enabled", False):
            raise ProtocolError("OFFROAD_DISABLED", "off-road mode is disabled for this profile")
        return {"mode": new_mode}, False, [(_set_system_mode, (new_mode,))]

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
                if command in {"wizard.confirm", "wizard.skip"}:
                    _set_wizard_error("SAVE_FAILED")
                response = error_response(
                    command_id,
                    "SAVE_FAILED",
                    "configuration could not be saved",
                    config_revision,
                    config_status,
                )
            else:
                _run_effects(effects)
                _leave_offroad_if_disabled()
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
            with state_lock:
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
                # Queue the response while the state lock is still held. A
                # concurrent telemetry build can only observe the state before
                # this command or after it, never between the state change and
                # its response.
                send_payload(response, telemetry=False)
        except Exception as error:
            logging.exception("Response delivery failed: %s", error)
        try:
            broadcast_telemetry()
        except Exception as error:
            logging.exception("Telemetry delivery failed: %s", error)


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
    """Queue one protocol message for the subscribed phone.

    Every message the daemon sends goes through here, so every one carries the
    protocol envelope and is refused if it is longer than the client accepts.
    """
    sender = get_notification_sender()
    if sender is None:
        return
    try:
        sender.enqueue(encode_notification(payload), telemetry=telemetry)
    except ProtocolError as error:
        logging.error("Notification not sent: %s", error.message)
    except (TransportBusy, TypeError, ValueError) as error:
        logging.error("Notification enqueue failed: %s", error)

def configure_receiver(source=None, replay_file=None):
    global receiver_source, receiver_status, receiver
    source = source or os.environ.get("TPMS_RECEIVER")
    if not source:
        source = "live" if config_data.get("radio", {}).get("enabled") else "none"
    if source not in {"none", "simulated", "replay", "live"}:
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
    elif source == "replay":
        fixture_path = replay_file or os.environ.get("TPMS_REPLAY_FILE")
        if not fixture_path:
            raise ValueError("TPMS_REPLAY_FILE is required for replay")
        receiver = ReplayReceiver(ReplayFixture.load(fixture_path))
        receiver_status = "loaded"
    else:
        receiver = LiveReceiver(config_data.get("radio", {}))
        receiver_status = "starting"
    reset_readings()
    return receiver


def make_learn_policy():
    """Return the pairing policy for the active receiver source.

    Live input must show repeated sightings before offering a candidate.
    Simulated and replayed input keep the simple first-unassigned policy.
    """
    if receiver_source == "live":
        radio = config_data.get("radio", {})
        return LiveLearnPolicy(
            min_sightings=radio.get("min_sightings", 2),
            sighting_window_sec=radio.get("sighting_window_sec", 150),
            candidate_limit=radio.get("candidate_limit", 8),
            protocols=radio.get("protocols"),
        )
    return FirstUnassignedPolicy()


def _offer_to_wizard(reading):
    """Offer a receiver reading as this wheel's candidate.

    Binding happens only when the phone sends wizard.confirm. Caller holds
    state_lock. Returns True when the visible candidate was created or updated.
    """
    if APP_STATE != "WIZARD" or wizard is None:
        return False
    return wizard.offer(reading) is not None


def on_receiver_reading(reading):
    with state_lock:
        offered = _offer_to_wizard(reading)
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
    # Unknown radio traffic must not create telemetry churn. A candidate
    # update or a reading for a saved sensor does need to reach the phone.
    if applied or offered:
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
        # Telemetry reads receiver.health while a receiver object exists, so
        # the fault must be recorded there too or it is never reported.
        current.health = "fault"
        logging.exception("Receiver failed: %s", error)
        return
    receiver_status = current.health


def broadcast_telemetry():
    if not tx_characteristic: return
    sender = get_notification_sender()
    if sender is None or not sender.subscribed:
        # No subscriber: skip building a payload that the sender would refuse.
        return
    send_payload(build_telemetry_payload(), telemetry=True)


def build_telemetry_payload():
    """The periodic state message: active profile, mode, receiver and tyres.

    It does not list the other profiles; clients read them with profile.list
    and profile.get. Its size therefore depends on the active profile only,
    not on how many profiles exist.
    """
    with state_lock:
        prof = get_active_profile()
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
            details = wizard.candidate_details or {}
            candidate_rssi = details.get("rssi")
            if (
                not isinstance(candidate_rssi, (int, float))
                or isinstance(candidate_rssi, bool)
                or not math.isfinite(candidate_rssi)
            ):
                candidate_rssi = None
            candidate_protocol = details.get("protocol")
            if (
                isinstance(candidate_protocol, bool)
                or not isinstance(candidate_protocol, int)
                or not 0 <= candidate_protocol <= 999
            ):
                candidate_protocol = None
            candidate_sightings = details.get("sightings")
            if (
                isinstance(candidate_sightings, bool)
                or not isinstance(candidate_sightings, int)
                or not 0 <= candidate_sightings <= 1_000_000
            ):
                candidate_sightings = None
            last_seen_mono = details.get("last_seen_mono")
            if (
                isinstance(last_seen_mono, (int, float))
                and not isinstance(last_seen_mono, bool)
                and math.isfinite(last_seen_mono)
            ):
                candidate_last_seen_sec = int(max(0, time.monotonic() - last_seen_mono))
            else:
                candidate_last_seen_sec = None
            # Validated configs always carry name, asset, layout and wheels, so
            # there is no fallback layout here to disagree with the profile.
            return {
                "v": PROTOCOL_VERSION,
                "state": "WIZARD",
                "config_status": config_status,
                "config_save_status": config_save_status,
                "config_revision": config_revision,
                "source": receiver_source,
                "receiver_status": receiver.health if receiver is not None else receiver_status,
                "wizard_profile_id": wizard.profile_id,
                "wizard_profile_name": w_prof.get("name"),
                "wizard_policy": wizard.policy.name,
                "wizard_error": wizard_error,
                "wizard_error_seq": wizard_error_seq,
                "wizard_session": wizard.session_id,
                "wizard_candidate": wizard.candidate,
                "wizard_candidate_protocol": candidate_protocol,
                "wizard_candidate_rssi": candidate_rssi,
                "wizard_candidate_sightings": candidate_sightings,
                "wizard_candidate_last_seen_sec": candidate_last_seen_sec,
                "wizard_saved_sensor": wizard.current_sensor_id,
                "detect_supported": bool(getattr(receiver, "supports_learn_request", False)),
                "step": wizard.current_wheel or "DONE",
                "step_num": wizard.step + 1,
                "total_steps": len(wizard.wheels),
                "asset": w_prof.get("asset"),
                "layout": w_prof.get("layout"),
            }
        return {
            "v": PROTOCOL_VERSION,
            "state": "MONITOR",
            "config_status": config_status,
            "config_save_status": config_save_status,
            "config_revision": config_revision,
            "source": receiver_source,
            "simulated": receiver_source == "simulated",
            "wizard_error": wizard_error,
            "wizard_error_seq": wizard_error_seq,
            "receiver_status": receiver.health if receiver is not None else receiver_status,
            "mode": SYSTEM_MODE,
            "active_profile": config_data.get("active_profile"),
            "name": prof.get("name"),
            "asset": prof.get("asset"),
            "layout": prof.get("layout"),
            "wheels": prof.get("wheels", []),
            "thresholds": known_thresholds(prof.get("thresholds")),
            "tires": tires_out,
        }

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
    loop = GLib.MainLoop()
    stop_reasons = []

    def stop_daemon(reason):
        # Exiting non-zero lets systemd (Restart=always) start the daemon again,
        # and the new process registers with BlueZ from scratch. Staying up
        # without a registration would leave the Pi invisible while systemd
        # reports the service as active.
        if not stop_reasons:
            stop_reasons.append(reason)
            logging.error("Stopping daemon: %s", reason)
        loop.quit()

    def bluez_owner_changed(owner):
        # dbus-python calls this with the current owner and on every change;
        # an empty name means bluetoothd has left the bus and every
        # registration made with it is gone.
        if not owner:
            stop_daemon("BlueZ is not on the system bus")

    def interfaces_removed(path, interfaces):
        # The adapter can disappear while bluetoothd stays on the bus (USB
        # reset, rfkill); every registration on it is gone with it.
        if str(path) == BLUEZ_ADAPTER_PATH and ADAPTER_IFACE in interfaces:
            stop_daemon("Bluetooth adapter was removed")

    bus.watch_name_owner(BLUEZ_SERVICE_NAME, bluez_owner_changed)
    bus.add_signal_receiver(
        interfaces_removed,
        signal_name="InterfacesRemoved",
        dbus_interface=DBUS_OM_IFACE,
        bus_name=BLUEZ_SERVICE_NAME,
    )
    adapter_path = BLUEZ_ADAPTER_PATH
    adapter_props = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), DBUS_PROP_IFACE)
    adapter_props.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))

    service_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), GATT_MANAGER_IFACE)
    ad_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), LE_ADVERTISING_MANAGER_IFACE)
    app, ad = BleApplication(bus), BleAdvertisement(bus, 0, on_release=stop_daemon)
    advertising = AdvertisementController(ad_manager, ad, on_error=stop_daemon)

    security_controller = SecurityController.from_bus(
        bus,
        adapter_path,
        os.environ.get("TPMS_CONTROL_SOCKET", "/run/lc150-tpms/control.sock"),
        advertising=advertising,
    )
    security_controller.start()
    logging.info("BLE pairing is closed; use the local pairing command to open a window")

    configure_receiver()
    receiver_thread = threading.Thread(target=receiver_loop, name="tpms-receiver", daemon=True)
    receiver_thread.start()

    start_notification_sender()
    service_manager.RegisterApplication(
        app.get_path(),
        {},
        reply_handler=lambda: logging.info("GATT application registered"),
        error_handler=lambda error: stop_daemon(f"GATT Error: {error}"),
    )
    advertising.register()

    threading.Thread(target=telemetry_loop, name="tpms-telemetry", daemon=True).start()
    logging.info("Daemon ready; receiver source=%s", receiver_source)
    if not stop_reasons:
        loop.run()
    if stop_reasons:
        raise SystemExit(1)

if __name__ == "__main__": main()
