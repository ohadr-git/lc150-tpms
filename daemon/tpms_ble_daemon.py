#!/usr/bin/env python3
import os, sys, time, json, random, logging, threading, subprocess, argparse, atexit
import dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

parser = argparse.ArgumentParser(description="LC150 TPMS BLE Gateway Daemon")
parser.add_argument("--mock", action="store_true", help="Run with simulated tire data instead of live RTL-SDR")
args, _ = parser.parse_known_args()

MOCK_MODE = args.mock or (os.environ.get("TPMS_MOCK", "0") == "1")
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
tx_lock = threading.Lock()
APP_STATE = "MONITOR"
SYSTEM_MODE = "HIGHWAY"
sdr_healthy = True if MOCK_MODE else False
rtl_proc = None
config_data = {}
tires = {}
wizard_target_profile = ""
wizard_step_idx = 0
wizard_bonded = {}
wizard_baselines = {}
tx_characteristic = None

DEFAULT_CONFIG = {
  "active_profile": "prado_150",
  "profiles": {
    "prado_150": {
      "name": "Land Cruiser 150",
      "layout": "5W",
      "asset": "lc150_2015",
      "wheels": ["FL", "FR", "RR", "RL", "SP"],
      "sensors": {"04D3C1": "FL", "04D3C2": "FR", "04D3C3": "RR", "04D3C4": "RL", "04D3C5": "SP"},
      "thresholds": {"target_psi": 35.0, "highway_low_psi": 28.0, "highway_check_psi": 31.0, "offroad_enabled": True, "offroad_target_psi": 18.0, "offroad_enter_psi": 24.0, "offroad_exit_psi": 29.0, "trail_min_safe_psi": 12.0, "trail_max_delta": 5.0, "temp_warn_c": 75.0}
    },
    "subaru_sedan": {
      "name": "Daily Sedan",
      "layout": "4W",
      "asset": "sedan",
      "wheels": ["FL", "FR", "RR", "RL"],
      "sensors": {"01A1B1": "FL", "01A1B2": "FR", "01A1B3": "RR", "01A1B4": "RL"},
      "thresholds": {"target_psi": 33.0, "highway_low_psi": 27.0, "highway_check_psi": 30.0, "offroad_enabled": False, "offroad_target_psi": 0.0, "offroad_enter_psi": 0.0, "offroad_exit_psi": 0.0, "trail_min_safe_psi": 0.0, "trail_max_delta": 0.0, "temp_warn_c": 75.0}
    },
    "moto_dirt": {
      "name": "KTM 450 Motocross",
      "layout": "2W_MOTO",
      "asset": "motocross",
      "wheels": ["FRONT", "REAR"],
      "sensors": {"02B2C1": "FRONT", "02B2C2": "REAR"},
      "thresholds": {"target_psi": 15.0, "highway_low_psi": 11.0, "highway_check_psi": 13.0, "offroad_enabled": False, "offroad_target_psi": 0.0, "offroad_enter_psi": 0.0, "offroad_exit_psi": 0.0, "trail_min_safe_psi": 0.0, "trail_max_delta": 0.0, "temp_warn_c": 75.0}
    },
    "box_trailer": {
      "name": "Utility Trailer",
      "layout": "2W_TRAILER",
      "asset": "trailer",
      "wheels": ["LEFT", "RIGHT"],
      "sensors": {"03C3D1": "LEFT", "03C3D2": "RIGHT"},
      "thresholds": {"target_psi": 50.0, "highway_low_psi": 42.0, "highway_check_psi": 46.0, "offroad_enabled": False, "offroad_target_psi": 0.0, "offroad_enter_psi": 0.0, "offroad_exit_psi": 0.0, "trail_min_safe_psi": 0.0, "trail_max_delta": 0.0, "temp_warn_c": 75.0}
    }
  }
}

def cleanup_rtl():
    global rtl_proc
    if rtl_proc and rtl_proc.poll() is None:
        rtl_proc.terminate()
        try:
            rtl_proc.wait(timeout=2)
        except Exception:
            rtl_proc.kill()

atexit.register(cleanup_rtl)

def load_config():
    global config_data
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                config_data = json.load(f)
            reset_tire_data()
            logging.info(f"Loaded config: Active={config_data.get('active_profile')}")
            return True
        except Exception as e:
            logging.error(f"Config load error: {e}")
    config_data = DEFAULT_CONFIG
    persist_config()
    reset_tire_data()
    return True

def is_mount_readonly(path):
    try:
        with open("/proc/mounts", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 4 and parts[1] == path:
                    return "ro" in parts[3].split(",")
    except Exception:
        pass
    return False

def persist_config():
    was_ro = is_mount_readonly(BOOT_DIR)
    try:
        if was_ro:
            subprocess.run(["sudo", "mount", "-o", "remount,rw", BOOT_DIR], check=False)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(config_data, f, indent=2)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, CONFIG_FILE)
        logging.info("Config persisted to boot partition")
    except Exception as e:
        logging.error(f"Persist error: {e}")
    finally:
        if was_ro:
            subprocess.run(["sudo", "mount", "-o", "remount,ro", BOOT_DIR], check=False)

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
        if MOCK_MODE:
            tires[w] = {
                "psi": round(base_p + random.uniform(-0.3, 0.3), 1),
                "temp": 24,
                "sensor_id": rev_sensors.get(w, "UNPAIRED"),
                "rssi": -65,
                "battery": "OK",
                "last_seen": now
            }
        else:
            tires[w] = {
                "psi": None,
                "temp": None,
                "sensor_id": rev_sensors.get(w, "UNPAIRED"),
                "rssi": None,
                "battery": "--",
                "last_seen": None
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
    @dbus.service.method(GATT_CHRC_IFACE)
    def StartNotify(self):
        self.notifying = True
        logging.info("BLE Client Subscribed. Streaming state...")
        threading.Thread(target=broadcast_telemetry, daemon=True).start()
    @dbus.service.method(GATT_CHRC_IFACE)
    def StopNotify(self):
        self.notifying = False

class UartTxCharacteristic(Characteristic):
    def __init__(self, bus, index, service):
        super().__init__(bus, index, UART_TX_UUID, ['notify'], service)
    def send_notification(self, text):
        if not self.notifying: return
        data = (text if text.endswith('\n') else text + '\n').encode('utf-8')
        with tx_lock:
            for i in range(0, len(data), 20):
                if not self.notifying:
                    break
                chunk = data[i:i + 20]
                try:
                    self.PropertiesChanged(GATT_CHRC_IFACE, {'Value': dbus.ByteArray(chunk)}, [])
                except Exception as e:
                    logging.error(f"BLE send err: {e}")
                    break
                time.sleep(0.012)
    @dbus.service.signal(DBUS_PROP_IFACE, signature='sa{sv}as')
    def PropertiesChanged(self, interface, changed, invalidated): pass

class UartRxCharacteristic(Characteristic):
    def __init__(self, bus, index, service):
        super().__init__(bus, index, UART_RX_UUID, ['write', 'write-without-response'], service)
        self.rx_buffer = ""
    @dbus.service.method(GATT_CHRC_IFACE, in_signature='aya{sv}')
    def WriteValue(self, value, options):
        try:
            self.rx_buffer += bytes(value).decode('utf-8', errors='ignore')
            while '\n' in self.rx_buffer:
                line, self.rx_buffer = self.rx_buffer.split('\n', 1)
                cmd = line.strip()
                if cmd:
                    handle_incoming_command(cmd)
        except Exception as e:
            logging.error(f"BLE cmd execution err: {e}")
            self.rx_buffer = ""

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

def handle_incoming_command(cmd):
    global APP_STATE, SYSTEM_MODE, wizard_step_idx, wizard_target_profile, wizard_bonded, wizard_baselines
    with state_lock:
        logging.info(f"Command received: {cmd[:60]}")
        if cmd.startswith("PROFILE:SELECT:"):
            pid = cmd.split(":")[-1]
            if pid in config_data.get("profiles", {}):
                config_data["active_profile"] = pid
                SYSTEM_MODE = "HIGHWAY"
                reset_tire_data(); persist_config()
                logging.info(f"Switched active profile to: {pid}")

        elif cmd.startswith("PROFILE:CREATE:"):
            try:
                payload = json.loads(cmd[len("PROFILE:CREATE:"):])
                pid = payload["id"]
                config_data["profiles"][pid] = payload
                config_data["active_profile"] = pid
                reset_tire_data(); persist_config()
                logging.info(f"Created profile: {pid}")
            except Exception as e:
                logging.error(f"PROFILE:CREATE err: {e}")

        elif cmd.startswith("PROFILE:DELETE:"):
            pid = cmd.split(":")[-1]
            if pid in config_data.get("profiles", {}) and len(config_data["profiles"]) > 1:
                del config_data["profiles"][pid]
                if config_data["active_profile"] == pid:
                    config_data["active_profile"] = list(config_data["profiles"].keys())[0]
                reset_tire_data(); persist_config()

        elif cmd.startswith("PROFILE:THRESHOLDS:"):
            try:
                payload = json.loads(cmd[len("PROFILE:THRESHOLDS:"):])
                pid = payload.get("id", config_data.get("active_profile"))
                if pid in config_data.get("profiles", {}):
                    config_data["profiles"][pid]["thresholds"].update(payload.get("thresholds", {}))
                    persist_config()
                    logging.info(f"Updated thresholds for {pid}")
            except Exception as e:
                logging.error(f"PROFILE:THRESHOLDS err: {e}")

        elif cmd.startswith("PROFILE:TIRES:ROTATE:"):
            try:
                payload = json.loads(cmd[len("PROFILE:TIRES:ROTATE:"):])
                pid = payload.get("id", config_data.get("active_profile"))
                swap_map = payload.get("swap_map", {})
                if pid in config_data.get("profiles", {}):
                    prof = config_data["profiles"][pid]
                    old_sensors = prof.get("sensors", {})
                    new_sensors = {}
                    for s_id, old_pos in old_sensors.items():
                        new_sensors[s_id] = swap_map.get(old_pos, old_pos)
                    prof["sensors"] = new_sensors
                    persist_config()
                    if pid == config_data.get("active_profile"):
                        reset_tire_data()
                    logging.info(f"[{pid}] Rotated sensor positions: {new_sensors}")
            except Exception as e:
                logging.error(f"PROFILE:TIRES:ROTATE err: {e}")

        elif cmd.startswith("PROFILE:SENSOR:MANUAL_BIND:"):
            try:
                payload = json.loads(cmd[len("PROFILE:SENSOR:MANUAL_BIND:"):])
                pid = payload.get("id", config_data.get("active_profile"))
                wheel = payload.get("wheel")
                sensor_id = payload.get("sensor_id", "").upper().strip()
                if pid in config_data.get("profiles", {}) and wheel and sensor_id:
                    prof = config_data["profiles"][pid]
                    prof["sensors"] = {k: v for k, v in prof.get("sensors", {}).items() if v != wheel and k != sensor_id}
                    prof["sensors"][sensor_id] = wheel
                    persist_config()
                    if pid == config_data.get("active_profile"):
                        reset_tire_data()
                    logging.info(f"[{pid}] Manually bound sensor {sensor_id} -> {wheel}")
            except Exception as e:
                logging.error(f"PROFILE:SENSOR:MANUAL_BIND err: {e}")

        elif cmd.startswith("PROFILE:WIZARD:START:"):
            pid = cmd.split(":")[-1]
            if pid in config_data.get("profiles", {}):
                wizard_target_profile = pid
                APP_STATE = "WIZARD"
                wizard_step_idx = 0
                wizard_bonded = {}
                wizard_baselines = {}
                logging.info(f"Starting wizard specifically for profile: {pid}")

        elif cmd == "WIZARD:CANCEL":
            APP_STATE = "MONITOR"
            wizard_baselines = {}
            logging.info("Wizard cancelled, returning to monitor")

        elif cmd == "SIM:DEFLATE_STEP":
            if MOCK_MODE and APP_STATE == "WIZARD" and wizard_target_profile in config_data.get("profiles", {}):
                prof = config_data["profiles"][wizard_target_profile]
                wheels = prof.get("wheels", [])
                if wizard_step_idx < len(wheels):
                    w = wheels[wizard_step_idx]
                    sim_id = f"0{random.randint(10,99)}D{random.randint(10,99)}"
                    wizard_bonded[sim_id] = w
                    wizard_step_idx += 1
                    logging.info(f"[{wizard_target_profile}] Sim bonded {sim_id} -> {w}. Step: {wizard_step_idx}/{len(wheels)}")
                    if wizard_step_idx >= len(wheels):
                        prof["sensors"] = wizard_bonded
                        persist_config()
                        if wizard_target_profile == config_data.get("active_profile"):
                            reset_tire_data()
                        APP_STATE = "MONITOR"

        elif cmd == "SIM:TOGGLE_MODE":
            SYSTEM_MODE = "OFFROAD" if SYSTEM_MODE == "HIGHWAY" else "HIGHWAY"
            if MOCK_MODE:
                prof = get_active_profile()
                tgt = 18.0 if SYSTEM_MODE == "OFFROAD" else prof.get("thresholds", {}).get("target_psi", 35.0)
                for w in tires:
                    if w != "SP":
                        tires[w]["psi"] = tgt + round(random.uniform(-0.3, 0.3), 1)

    threading.Thread(target=broadcast_telemetry, daemon=True).start()

def normalize_tpms_frame(raw):
    if raw.get("type") != "TPMS":
        return None
    sensor_id = str(raw.get("id", "")).upper().strip()
    if sensor_id.startswith("0X"):
        sensor_id = sensor_id[2:]
    if not sensor_id:
        return None

    if "pressure_kPa" in raw:
        psi = float(raw["pressure_kPa"]) / 6.89476
    elif "pressure_PSI" in raw:
        psi = float(raw["pressure_PSI"])
    elif "pressure_bar" in raw:
        psi = float(raw["pressure_bar"]) * 14.5038
    else:
        return None

    temp_c = round(float(raw["temperature_C"]), 1) if "temperature_C" in raw else None
    bat_raw = raw.get("battery_ok", 1)
    battery = "OK" if bat_raw in (1, True, "OK") else "LOW"
    rssi = round(float(raw["rssi"]), 1) if "rssi" in raw else None

    return {
        "id": sensor_id,
        "psi": round(psi, 1),
        "temp": temp_c,
        "battery": battery,
        "rssi": rssi
    }

def process_live_tpms_packet(pkt):
    global APP_STATE, SYSTEM_MODE, wizard_step_idx, wizard_bonded, wizard_baselines
    changed = False
    with state_lock:
        sid = pkt["id"]
        if APP_STATE == "WIZARD" and wizard_target_profile in config_data.get("profiles", {}):
            if sid not in wizard_bonded:
                if sid not in wizard_baselines:
                    wizard_baselines[sid] = pkt["psi"]
                    logging.info(f"[WIZARD] Baseline for {sid}: {pkt['psi']} PSI")
                elif (wizard_baselines[sid] - pkt["psi"]) >= 1.5:
                    prof = config_data["profiles"][wizard_target_profile]
                    wheels = prof.get("wheels", [])
                    if wizard_step_idx < len(wheels):
                        w = wheels[wizard_step_idx]
                        wizard_bonded[sid] = w
                        wizard_step_idx += 1
                        wizard_baselines = {}
                        changed = True
                        logging.info(f"[WIZARD] Deflation detected! Bonded {sid} -> {w} ({wizard_step_idx}/{len(wheels)})")
                        if wizard_step_idx >= len(wheels):
                            prof["sensors"] = wizard_bonded
                            persist_config()
                            if wizard_target_profile == config_data.get("active_profile"):
                                reset_tire_data()
                            APP_STATE = "MONITOR"
                            logging.info(f"[WIZARD] Completed for {wizard_target_profile}")
        elif APP_STATE == "MONITOR":
            prof = get_active_profile()
            sensors = prof.get("sensors", {})
            wheel = sensors.get(sid)
            if wheel and wheel in tires:
                tires[wheel]["psi"] = pkt["psi"]
                tires[wheel]["temp"] = pkt["temp"]
                tires[wheel]["battery"] = pkt["battery"]
                tires[wheel]["rssi"] = pkt["rssi"]
                tires[wheel]["last_seen"] = time.time()
                changed = True
                logging.info(f"[LIVE] {wheel} ({sid}): {pkt['psi']} PSI, {pkt['temp']} C, RSSI {pkt['rssi']}")

                th = prof.get("thresholds", {})
                if th.get("offroad_enabled", False):
                    road_pressures = [d["psi"] for w, d in tires.items() if w != "SP" and d["psi"] is not None]
                    if road_pressures:
                        avg_psi = sum(road_pressures) / len(road_pressures)
                        if SYSTEM_MODE == "HIGHWAY" and avg_psi <= th.get("offroad_enter_psi", 24.0):
                            SYSTEM_MODE = "OFFROAD"
                            logging.info(f"Auto-switched to OFFROAD (avg {avg_psi:.1f} PSI)")
                        elif SYSTEM_MODE == "OFFROAD" and avg_psi >= th.get("offroad_exit_psi", 29.0):
                            SYSTEM_MODE = "HIGHWAY"
                            logging.info(f"Auto-switched to HIGHWAY (avg {avg_psi:.1f} PSI)")
    if changed:
        broadcast_telemetry()

def rtl_433_worker():
    global sdr_healthy, rtl_proc
    while True:
        try:
            logging.info(f"Starting rtl_433: {' '.join(RTL_CMD)}")
            rtl_proc = subprocess.Popen(
                RTL_CMD,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1
            )
            sdr_healthy = True
            broadcast_telemetry()
            for line in rtl_proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                pkt = normalize_tpms_frame(raw)
                if pkt:
                    process_live_tpms_packet(pkt)
        except Exception as e:
            logging.error(f"rtl_433 worker error: {e}")
        finally:
            sdr_healthy = False
            if rtl_proc and rtl_proc.poll() is None:
                rtl_proc.terminate()
            broadcast_telemetry()
        logging.warning("rtl_433 exited; restarting in 3s...")
        time.sleep(3)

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
                "psi": round(d["psi"], 1) if d["psi"] is not None else None,
                "temp": d["temp"],
                "sensor_id": d["sensor_id"],
                "battery": d["battery"],
                "rssi": d["rssi"],
                "last_seen_sec": int(now - d["last_seen"]) if d["last_seen"] is not None else None
            }

        if APP_STATE == "WIZARD":
            w_prof = config_data.get("profiles", {}).get(wizard_target_profile, {})
            wheels = w_prof.get("wheels", [])
            payload = {
                "state": "WIZARD",
                "mock_mode": MOCK_MODE,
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
                "mode": SYSTEM_MODE,
                "mock_mode": MOCK_MODE,
                "sdr_healthy": sdr_healthy,
                "active_profile": config_data.get("active_profile"),
                "name": prof.get("name", "Vehicle"),
                "asset": prof.get("asset", "lc150_2015"),
                "layout": prof.get("layout", "5W"),
                "wheels": prof.get("wheels", ["FL", "FR", "RR", "RL"]),
                "thresholds": prof.get("thresholds", {}),
                "profiles": p_list,
                "tires": tires_out
            }
    msg = json.dumps(payload) + "\n"
    tx_characteristic.send_notification(msg)

def heartbeat_loop():
    while True:
        time.sleep(2.0 if MOCK_MODE else 5.0)
        if MOCK_MODE:
            with state_lock:
                if APP_STATE == "MONITOR":
                    for w in tires:
                        if tires[w]["psi"] is not None:
                            tires[w]["psi"] = round(tires[w]["psi"] + random.uniform(-0.1, 0.1), 1)
        broadcast_telemetry()

def main():
    load_config()
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    adapter_path = "/org/bluez/hci0"
    adapter_props = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), DBUS_PROP_IFACE)
    adapter_props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True))

    service_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), GATT_MANAGER_IFACE)
    ad_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), LE_ADVERTISING_MANAGER_IFACE)
    app, ad = BleApplication(bus), BleAdvertisement(bus, 0)
    service_manager.RegisterApplication(app.get_path(), {}, reply_handler=lambda: None, error_handler=lambda e: logging.error(f"GATT Error: {e}"))
    ad_manager.RegisterAdvertisement(ad.get_path(), {}, reply_handler=lambda: logging.info("BLE Advertising Active"), error_handler=lambda e: logging.error(f"Ad Error: {e}"))

    if not MOCK_MODE:
        threading.Thread(target=rtl_433_worker, daemon=True).start()
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    logging.info(f"Daemon ready (mode={'MOCK' if MOCK_MODE else 'LIVE-SDR'})")
    GLib.MainLoop().run()

if __name__ == "__main__": main()
