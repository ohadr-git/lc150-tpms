"""Receiver-driven sensor pairing wizard.

The wizard walks a profile's wheels in order. A learn policy proposes a
candidate sensor for the current wheel. The user confirms that candidate or
skips the wheel. Skipping leaves the wheel's saved sensor untouched.
"""

import math
import time
import uuid
from collections import deque
from statistics import median


class LearnPolicy:
    """Decides whether a reading can be offered as a candidate.

    Implementations must be pure: they inspect the reading and the wizard
    context and return True or False. They must not bind or persist anything.
    """

    name = "base"

    def accept(self, reading, context):
        raise NotImplementedError

    def propose(self, reading, context):
        """Return candidate details, or None when this reading is not eligible."""
        if not self.accept(reading, context):
            return None
        sensor_id = reading.get("sensor_id")
        if not isinstance(sensor_id, str):
            return None
        rssi = reading.get("rssi")
        if not isinstance(rssi, (int, float)) or isinstance(rssi, bool) or not math.isfinite(rssi):
            rssi = None
        last_seen = reading.get("received_mono")
        if not isinstance(last_seen, (int, float)) or isinstance(last_seen, bool) or not math.isfinite(last_seen):
            last_seen = time.monotonic()
        return {
            "sensor_id": sensor_id.upper(),
            "protocol": reading.get("protocol"),
            "rssi": rssi,
            "sightings": 1,
            "last_seen_mono": last_seen,
        }

    def is_better(self, candidate, current, context):
        """Whether a waiting candidate may replace the one on screen."""
        return False


# MOCK-SDR:wizard-first-unassigned-policy
class FirstUnassignedPolicy(LearnPolicy):
    """Offer the first sensor id that is not already assigned.

    Re-offering the sensor already saved on the current wheel is allowed, so
    a wheel can be relearned without clearing it first. Suitable only for
    simulated or replayed input. A real radio also hears sensors on nearby
    vehicles, so live pairing needs a policy that confirms the target tyre
    (for example a deliberate pressure drop, signal strength and repeated
    frames).
    """

    name = "first_unassigned"

    def accept(self, reading, context):
        sensor_id = reading.get("sensor_id")
        if not isinstance(sensor_id, str):
            return False
        sensor_id = sensor_id.upper()
        if sensor_id == context.get("current_sensor_id"):
            return True
        return sensor_id not in context["assigned_ids"] and sensor_id not in context["session_ids"]


class LiveLearnPolicy(LearnPolicy):
    """Offer a repeated, strong recent sensor heard by the live receiver.

    Sightings are tracked per wheel step. RSSI only ranks candidates; it never
    binds one. The owner must still press CONFIRM.
    """

    name = "live_repeated"

    def __init__(
        self,
        min_sightings=2,
        sighting_window_sec=150,
        candidate_limit=8,
        protocols=None,
        clock=time.monotonic,
    ):
        self.min_sightings = int(min_sightings)
        self.sighting_window_sec = float(sighting_window_sec)
        self.candidate_limit = int(candidate_limit)
        self.protocols = tuple(protocols or ())
        self.clock = clock
        self._step = None
        self._tracked = {}

    def _reset_for_step(self, step):
        if step != self._step:
            self._step = step
            self._tracked = {}

    def _now(self, reading):
        value = reading.get("received_mono")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            return float(value)
        return float(self.clock())

    def _prune(self, entry, now):
        cutoff = now - self.sighting_window_sec
        sightings = entry["sightings"]
        while sightings and sightings[0][0] < cutoff:
            sightings.popleft()

    def _rank(self, entry):
        rssi_values = [rssi for _seen, rssi in entry["sightings"] if rssi is not None]
        signal = median(rssi_values) if rssi_values else -math.inf
        return (len(entry["sightings"]), signal, entry["last_seen_mono"])

    def _detail_rank(self, detail):
        rssi = detail.get("rssi")
        signal = rssi if isinstance(rssi, (int, float)) and not isinstance(rssi, bool) else -math.inf
        return (
            int(detail.get("sightings") or 0),
            signal,
            detail.get("last_seen_mono") or 0,
        )

    def _eligible(self, sensor_id, context):
        if sensor_id in context.get("session_ids", set()):
            return False
        if sensor_id == context.get("current_sensor_id"):
            return True
        return sensor_id not in context.get("assigned_ids", set())

    def _details(self, sensor_id, entry):
        rssi_values = [rssi for _seen, rssi in entry["sightings"] if rssi is not None]
        return {
            "sensor_id": sensor_id,
            "protocol": entry.get("protocol"),
            "rssi": round(float(median(rssi_values)), 1) if rssi_values else None,
            "sightings": len(entry["sightings"]),
            "last_seen_mono": entry["last_seen_mono"],
        }

    def _best(self, now):
        best = None
        best_rank = None
        for sensor_id in list(self._tracked):
            entry = self._tracked[sensor_id]
            self._prune(entry, now)
            if not entry["sightings"]:
                del self._tracked[sensor_id]
                continue
            if len(entry["sightings"]) < self.min_sightings:
                continue
            rank = self._rank(entry)
            if best is None or rank > best_rank:
                best = self._details(sensor_id, entry)
                best_rank = rank
        return best

    def accept(self, reading, context):
        """Record the sighting and report whether a candidate is available."""
        return self.propose(reading, context) is not None

    def propose(self, reading, context):
        step = context.get("step")
        self._reset_for_step(step)
        now = self._now(reading)
        sensor_id = reading.get("sensor_id")
        if not isinstance(sensor_id, str):
            return None
        sensor_id = sensor_id.upper()
        if not self._eligible(sensor_id, context):
            return None
        protocol = reading.get("protocol")
        if self.protocols and protocol not in self.protocols:
            return None

        entry = self._tracked.get(sensor_id)
        if entry is None:
            if len(self._tracked) >= self.candidate_limit:
                worst_id = min(self._tracked, key=lambda item: self._rank(self._tracked[item]))
                worst_rank = self._rank(self._tracked[worst_id])
                new_rank = (1, reading.get("rssi") if self._finite_number(reading.get("rssi")) else -math.inf, now)
                if new_rank <= worst_rank:
                    return self._best(now)
                del self._tracked[worst_id]
            entry = {
                "protocol": protocol,
                "sightings": deque(),
                "last_seen_mono": now,
            }
            self._tracked[sensor_id] = entry
        rssi = reading.get("rssi")
        entry["sightings"].append((now, rssi if self._finite_number(rssi) else None))
        entry["last_seen_mono"] = now
        if protocol is not None:
            entry["protocol"] = protocol
        self._prune(entry, now)
        return self._best(now)

    @staticmethod
    def _finite_number(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def is_better(self, candidate, current, context):
        return self._detail_rank(candidate) > self._detail_rank(current or {})


class PairingWizard:
    def __init__(
        self,
        profile_id,
        wheels,
        known_sensor_ids,
        policy,
        existing_sensors=None,
        session_id=None,
    ):
        """known_sensor_ids: ids already bound in any profile.

        existing_sensors is this profile's saved sensor-to-wheel map. It lets
        the policy offer the sensor already saved on the current wheel.
        """
        self.profile_id = profile_id
        self.wheels = list(wheels)
        self.policy = policy
        self.existing_ids = {sensor_id.upper() for sensor_id in known_sensor_ids}
        self.existing_sensors = {
            str(sensor_id).upper(): wheel for sensor_id, wheel in (existing_sensors or {}).items()
        }
        self.bound = {}
        self.step = 0
        self.candidate = None
        self.candidate_details = None
        self.session_id = session_id or uuid.uuid4().hex

    @property
    def completed(self):
        return self.step >= len(self.wheels)

    @property
    def current_wheel(self):
        return None if self.completed else self.wheels[self.step]

    @property
    def current_sensor_id(self):
        wheel = self.current_wheel
        if wheel is None:
            return None
        for sensor_id, saved_wheel in self.existing_sensors.items():
            if saved_wheel == wheel:
                return sensor_id
        return None

    def context(self):
        return {
            "profile_id": self.profile_id,
            "wheel": self.current_wheel,
            "step": self.step,
            "total_steps": len(self.wheels),
            "assigned_ids": set(self.existing_ids),
            "session_ids": set(self.bound),
            "current_sensor_id": self.current_sensor_id,
        }

    def offer(self, reading):
        """Offer a candidate sensor for the current wheel, without binding it."""
        if self.completed:
            return None
        context = self.context()
        proposal = self.policy.propose(reading, context)
        if not proposal:
            return None
        sensor_id = proposal.get("sensor_id")
        if not isinstance(sensor_id, str):
            return None
        sensor_id = sensor_id.upper()
        proposal = dict(proposal)
        proposal["sensor_id"] = sensor_id
        if self.candidate is None:
            self.candidate = sensor_id
            self.candidate_details = proposal
            return self.candidate
        if sensor_id == self.candidate:
            self.candidate_details = proposal
            return self.candidate
        if self.policy.is_better(proposal, self.candidate_details, context):
            self.candidate = sensor_id
            self.candidate_details = proposal
            return self.candidate
        return None

    def confirm(self, step):
        """Bind the candidate to the current wheel and advance."""
        if self.completed:
            raise ValueError("wizard is complete")
        if step != self.step:
            raise ValueError("stale wizard step")
        if self.candidate is None:
            raise ValueError("no candidate sensor")
        sensor_id = self.candidate
        wheel = self.current_wheel
        self.bound[sensor_id] = wheel
        self.candidate = None
        self.candidate_details = None
        self.step += 1
        return sensor_id, wheel

    def skip(self, step):
        """Leave the current wheel unchanged and advance."""
        if self.completed:
            raise ValueError("wizard is complete")
        if step != self.step:
            raise ValueError("stale wizard step")
        wheel = self.current_wheel
        self.candidate = None
        self.candidate_details = None
        self.step += 1
        return wheel

    def result_sensors(self):
        return dict(self.bound)
