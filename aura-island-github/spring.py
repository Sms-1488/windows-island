"""Spring physics engine and color math for smooth Dynamic Island animations."""

from __future__ import annotations

from PySide6.QtGui import QColor


def clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = clamp(t, 0.0, 1.0)
    return QColor(
        int(c1.red() + (c2.red() - c1.red()) * t),
        int(c1.green() + (c2.green() - c1.green()) * t),
        int(c1.blue() + (c2.blue() - c1.blue()) * t),
        int(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
    )


class SpringValue:
    """Critically/under-damped spring oscillator with 2x sub-stepping."""

    __slots__ = ("value", "target", "velocity", "stiffness", "damping", "epsilon")

    def __init__(
        self,
        initial: float = 0.0,
        stiffness: float = 270.0,
        damping: float = 27.0,
        epsilon: float = 0.02,
    ) -> None:
        self.value = float(initial)
        self.target = float(initial)
        self.velocity = 0.0
        self.stiffness = float(stiffness)
        self.damping = float(damping)
        self.epsilon = float(epsilon)

    def set_params(self, stiffness: float, damping: float) -> None:
        self.stiffness = float(stiffness)
        self.damping = float(damping)

    def set_target(self, target: float) -> bool:
        t = float(target)
        if abs(t - self.target) > 1e-6:
            self.target = t
            return True
        return not self.is_settled()

    def snap(self, value: float) -> None:
        v = float(value)
        self.value = v
        self.target = v
        self.velocity = 0.0

    def is_settled(self) -> bool:
        return (
            abs(self.value - self.target) <= self.epsilon
            and abs(self.velocity) <= self.epsilon * 2.0
        )

    def step(self, dt: float) -> bool:
        """Advance spring by dt seconds. Returns True if still animating."""
        if self.is_settled():
            self.value = self.target
            self.velocity = 0.0
            return False

        # Clamp dt to avoid numerical instability on resume/lag spikes
        sub_dt = min(dt, 0.033) * 0.5
        k = self.stiffness
        d = self.damping
        tgt = self.target

        for _ in range(2):
            force = (tgt - self.value) * k
            accel = force - self.velocity * d
            self.velocity += accel * sub_dt
            self.value += self.velocity * sub_dt

        if self.is_settled():
            self.value = tgt
            self.velocity = 0.0
            return False
        return True
