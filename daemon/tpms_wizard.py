"""Receiver-driven sensor pairing wizard.

The wizard walks a profile's wheels in order. For each wheel it asks a learn
policy whether an incoming reading is the sensor to bind. Readings come from
whatever receiver is active, so the same wizard serves simulated, replayed
and future live input. Only the policy decides which reading is accepted.
"""


class LearnPolicy:
    """Decides whether a reading should be bound to the current wheel.

    Implementations must be pure: they inspect the reading and the wizard
    context and return True or False. They must not bind or persist anything.
    """

    name = "base"

    def accept(self, reading, context):
        raise NotImplementedError


# MOCK-SDR:wizard-first-unassigned-policy
class FirstUnassignedPolicy(LearnPolicy):
    """Accept the first sensor id that is not already assigned.

    Suitable only for simulated or replayed input. A real radio also hears
    sensors on nearby vehicles, so live pairing needs a policy that confirms
    the target tyre (for example a deliberate pressure drop, signal strength
    and repeated frames).
    """

    name = "first_unassigned"

    def accept(self, reading, context):
        sensor_id = reading.get("sensor_id")
        if not isinstance(sensor_id, str):
            return False
        sensor_id = sensor_id.upper()
        return sensor_id not in context["assigned_ids"] and sensor_id not in context["session_ids"]


class PairingWizard:
    def __init__(self, profile_id, wheels, known_sensor_ids, policy):
        """known_sensor_ids: ids already bound in any profile."""
        self.profile_id = profile_id
        self.wheels = list(wheels)
        self.policy = policy
        self.existing_ids = {sensor_id.upper() for sensor_id in known_sensor_ids}
        self.bound = {}
        self.step = 0

    @property
    def completed(self):
        return self.step >= len(self.wheels)

    @property
    def current_wheel(self):
        return None if self.completed else self.wheels[self.step]

    def context(self):
        return {
            "profile_id": self.profile_id,
            "wheel": self.current_wheel,
            "step": self.step,
            "total_steps": len(self.wheels),
            "assigned_ids": set(self.existing_ids),
            "session_ids": set(self.bound),
        }

    def offer(self, reading):
        """Return (sensor_id, wheel) when the reading is bound, else None."""
        if self.completed or not self.policy.accept(reading, self.context()):
            return None
        sensor_id = reading["sensor_id"].upper()
        wheel = self.current_wheel
        self.bound[sensor_id] = wheel
        self.step += 1
        return sensor_id, wheel

    def result_sensors(self):
        return dict(self.bound)
