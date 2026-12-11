"""Receiver-driven sensor pairing wizard.

The wizard walks a profile's wheels in order. A learn policy proposes a
candidate sensor for the current wheel. The user confirms that candidate or
skips the wheel. Skipping leaves the wheel's saved sensor untouched.
"""


class LearnPolicy:
    """Decides whether a reading can be offered as a candidate.

    Implementations must be pure: they inspect the reading and the wizard
    context and return True or False. They must not bind or persist anything.
    """

    name = "base"

    def accept(self, reading, context):
        raise NotImplementedError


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


class PairingWizard:
    def __init__(self, profile_id, wheels, known_sensor_ids, policy, existing_sensors=None):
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
        if self.completed or self.candidate is not None:
            return None
        if not self.policy.accept(reading, self.context()):
            return None
        sensor_id = reading.get("sensor_id")
        if not isinstance(sensor_id, str):
            return None
        self.candidate = sensor_id.upper()
        return self.candidate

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
        self.step += 1
        return wheel

    def result_sensors(self):
        return dict(self.bound)
