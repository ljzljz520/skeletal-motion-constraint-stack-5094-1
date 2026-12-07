"""Constraint library.

Every constraint reads world poses from a snapshot handed to it by the
evaluator and proposes a new *world* transform for its single owner bone.
Residuals are defined per constraint kind so the solver can prove convergence
or infeasibility instead of silently clamping.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .math3d import EPS, Quat, Transform, Vec3, clamp, euler_delta_magnitude, wrap_pi

FORWARD = Vec3(0.0, 1.0, 0.0)


@dataclass
class ConstraintResult:
    proposed_world: Transform
    residual_before: float
    residual_after: float
    note: str = ""
    numbers: dict = field(default_factory=dict)


def blend(current: Transform, proposed: Transform, influence: float) -> Transform:
    influence = clamp(influence, 0.0, 1.0)
    return Transform(
        current.p.lerp(proposed.p, influence),
        current.q.slerp(proposed.q, influence),
    )


class Constraint:
    kind = "base"

    def __init__(self, name, owner, influence=1.0, enabled=True, soft=False):
        self.name = name
        self.owner = owner
        self.influence = influence
        self.enabled = enabled
        # Soft constraints may be disconnected when they contend with a hard one.
        self.soft = soft
        self.disconnected = False
        self.disconnect_reason = ""

    def reads(self) -> Set[str]:
        return set()

    def writes(self) -> Set[str]:
        return {self.owner}

    def describe_targets(self) -> List[str]:
        return []

    def residual(self, worlds: Dict[str, Transform]) -> float:
        raise NotImplementedError

    def propose(self, skeleton, worlds: Dict[str, Transform]) -> ConstraintResult:
        raise NotImplementedError

    def params_text(self) -> str:
        return f"influence={self.influence:.2f}"

    def reset_runtime(self):
        self.disconnected = False
        self.disconnect_reason = ""


class CopyRotation(Constraint):
    kind = "copy_rotation"

    def __init__(self, name, owner, target, influence=1.0, enabled=True, soft=False,
                 offset=Quat.identity()):
        super().__init__(name, owner, influence, enabled, soft)
        self.target = target
        self.offset = offset

    def reads(self):
        return {self.target}

    def describe_targets(self):
        return [self.target]

    def residual(self, worlds):
        delta = worlds[self.owner].q.inverse() * worlds[self.target].q * self.offset
        return euler_delta_magnitude(delta)

    def propose(self, skeleton, worlds):
        cur = worlds[self.owner]
        tgt = worlds[self.target]
        before = self.residual(worlds)
        proposed = Transform(cur.p, tgt.q * self.offset)
        out = blend(cur, proposed, self.influence)
        after_worlds = dict(worlds)
        after_worlds[self.owner] = out
        return ConstraintResult(out, before, self.residual(after_worlds),
                                numbers={"angle_rad": before})

    def params_text(self):
        return f"target={self.target}, influence={self.influence:.2f}"


class CopyLocation(Constraint):
    kind = "copy_location"

    def __init__(self, name, owner, target, influence=1.0, enabled=True, soft=False,
                 use_tail=False, offset=Vec3()):
        super().__init__(name, owner, influence, enabled, soft)
        self.target = target
        self.use_tail = use_tail
        self.offset = offset

    def reads(self):
        return {self.target}

    def describe_targets(self):
        return [self.target]

    def _target_pos(self, skeleton, worlds):
        wt = worlds[self.target]
        if self.use_tail:
            d = wt.q.rotate(FORWARD) * skeleton.bones[self.target].length
            return wt.p + d
        return wt.p + self.offset

    def residual(self, worlds):
        # Distance form so it stays meaningful even without skeleton lengths.
        return (worlds[self.owner].p - worlds[self.target].p).length()

    def propose(self, skeleton, worlds):
        cur = worlds[self.owner]
        goal = self._target_pos(skeleton, worlds)
        before = (cur.p - goal).length()
        proposed = Transform(goal, cur.q)
        out = blend(cur, proposed, self.influence)
        after = (out.p - goal).length()
        return ConstraintResult(out, before, after,
                                numbers={"distance": before})

    def params_text(self):
        return f"target={self.target}, influence={self.influence:.2f}"


class TrackTo(Constraint):
    """Rotate the owner so its local +Y axis points at the target's head."""
    kind = "track_to"

    def __init__(self, name, owner, target, influence=1.0, enabled=True, soft=False):
        super().__init__(name, owner, influence, enabled, soft)
        self.target = target

    def reads(self):
        return {self.target}

    def describe_targets(self):
        return [self.target]

    def _aim_error(self, worlds):
        owner_w = worlds[self.owner]
        forward = owner_w.q.rotate(FORWARD).normalized()
        direction = (worlds[self.target].p - owner_w.p)
        if direction.length() < EPS:
            return 0.0
        direction = direction.normalized()
        return math.acos(clamp(forward.dot(direction), -1.0, 1.0))

    def residual(self, worlds):
        return self._aim_error(worlds)

    def propose(self, skeleton, worlds):
        cur = worlds[self.owner]
        before = self._aim_error(worlds)
        direction = worlds[self.target].p - cur.p
        if direction.length() < EPS:
            return ConstraintResult(cur, before, before, note="coincident target")
        direction = direction.normalized()
        forward = cur.q.rotate(FORWARD).normalized()
        delta = Quat.shortest_arc(forward, direction)
        proposed = Transform(cur.p, delta * cur.q)
        out = blend(cur, proposed, self.influence)
        after_worlds = dict(worlds)
        after_worlds[self.owner] = out
        return ConstraintResult(out, before, self._aim_error(after_worlds),
                                numbers={"aim_error_rad": before})

    def params_text(self):
        return f"target={self.target} (aim +Y), influence={self.influence:.2f}"


class LimitRotation(Constraint):
    """Clamp owner local-space euler angles to [min, max] per XYZ axis."""
    kind = "limit_rotation"

    def __init__(self, name, owner, limits, influence=1.0, enabled=True, soft=False):
        super().__init__(name, owner, influence, enabled, soft)
        # limits: dict axis -> (min_rad, max_rad); missing axes are unbounded.
        self.limits = dict(limits)

    def reads(self):
        return set()

    def describe_targets(self):
        return []

    def _violation(self, euler):
        v = 0.0
        for i, axis in enumerate(("x", "y", "z")):
            if axis in self.limits:
                lo, hi = self.limits[axis]
                v = max(v, max(0.0, lo - euler[i]), max(0.0, euler[i] - hi))
        return v

    def residual(self, worlds):
        local = worlds  # placeholder to keep signature; evaluated locally below
        raise RuntimeError("LimitRotation.residual needs skeleton; use violation_local")

    def violation_local(self, skeleton, owner_world):
        local_t = skeleton.world_to_local(self.owner, owner_world)
        return self._violation(local_t.q.to_euler())

    def propose(self, skeleton, worlds):
        cur_world = worlds[self.owner]
        cur_local = skeleton.world_to_local(self.owner, cur_world)
        euler = cur_local.q.to_euler()
        before = self._violation(euler)
        clamped = []
        for i, axis in enumerate(("x", "y", "z")):
            v = euler[i]
            if axis in self.limits:
                lo, hi = self.limits[axis]
                v = clamp(v, lo, hi)
            clamped.append(v)
        q_clamped = Quat.from_euler(*clamped)
        proposed_local = Transform(cur_local.p, q_clamped)
        proposed_world = skeleton.to_world_local(self.owner, proposed_local)
        out_world = blend(cur_world, proposed_world, self.influence)
        after = self.violation_local(skeleton, out_world)
        return ConstraintResult(out_world, before, after,
                                numbers={"euler": euler, "clamped": clamped})

    def params_text(self):
        parts = [f"{a}[{lo:.2f},{hi:.2f}]" for a, (lo, hi) in sorted(self.limits.items())]
        return "limits " + ",".join(parts) + f", influence={self.influence:.2f}"


class LimitDistance(Constraint):
    """Keep the distance between owner head and target head inside a band."""
    kind = "limit_distance"

    def __init__(self, name, owner, target, min_dist, max_dist,
                 influence=1.0, enabled=True, soft=False):
        super().__init__(name, owner, influence, enabled, soft)
        self.target = target
        self.min_dist = min_dist
        self.max_dist = max_dist

    def reads(self):
        return {self.target}

    def describe_targets(self):
        return [self.target]

    def _distance(self, worlds):
        return (worlds[self.owner].p - worlds[self.target].p).length()

    def residual(self, worlds):
        d = self._distance(worlds)
        return max(0.0, self.min_dist - d, d - self.max_dist)

    def propose(self, skeleton, worlds):
        cur = worlds[self.owner]
        before = self.residual(worlds)
        d = self._distance(worlds)
        target_pos = worlds[self.target].p
        if d < EPS:
            direction = Vec3(0.0, 1.0, 0.0)
            d = EPS
        else:
            direction = (cur.p - target_pos).normalized()
        wanted = clamp(d, self.min_dist, self.max_dist)
        proposed = Transform(target_pos + direction * wanted, cur.q)
        out = blend(cur, proposed, self.influence)
        after_worlds = dict(worlds)
        after_worlds[self.owner] = out
        return ConstraintResult(out, before, self.residual(after_worlds),
                                numbers={"distance": d, "wanted": wanted})

    def params_text(self):
        return (f"target={self.target}, band=[{self.min_dist:.2f},"
                f"{self.max_dist:.2f}], influence={self.influence:.2f}")


CONSTRAINT_TYPES = {
    c.kind: c for c in (CopyRotation, CopyLocation, TrackTo,
                        LimitRotation, LimitDistance)
}
