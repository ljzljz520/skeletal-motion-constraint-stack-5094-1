"""Minimal pure-stdlib 3D math: Vec3, Quaternion and rigid Transform.

Quaternions are stored as (w, x, y, z). Everything is normalised on multiply
and slerp so downstream pose fingerprints stay deterministic.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

EPS = 1.0e-9


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def wrap_pi(a):
    """Wrap an angle in radians to (-pi, pi]."""
    a = (a + math.pi) % (2.0 * math.pi) - math.pi
    if a <= -math.pi:
        a += 2.0 * math.pi
    return a


@dataclass(frozen=True)
class Vec3:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def __add__(self, o):
        return Vec3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vec3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __neg__(self):
        return Vec3(-self.x, -self.y, -self.z)

    def __mul__(self, s):
        return Vec3(self.x * s, self.y * s, self.z * s)

    __rmul__ = __mul__

    def __truediv__(self, s):
        return Vec3(self.x / s, self.y / s, self.z / s)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o):
        return Vec3(
            self.y * o.z - self.z * o.y,
            self.z * o.x - self.x * o.z,
            self.x * o.y - self.y * o.x,
        )

    def length(self):
        return math.sqrt(self.dot(self))

    def normalized(self):
        n = self.length()
        if n < EPS:
            return Vec3(0.0, 0.0, 0.0)
        return self / n

    def to_tuple(self):
        return (self.x, self.y, self.z)

    @staticmethod
    def from_tuple(t):
        return Vec3(t[0], t[1], t[2])

    def lerp(self, o, t):
        return Vec3(
            self.x + (o.x - self.x) * t,
            self.y + (o.y - self.y) * t,
            self.z + (o.z - self.z) * t,
        )


@dataclass(frozen=True)
class Quat:
    w: float = 1.0
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def normalized(self):
        n = math.sqrt(self.w * self.w + self.x * self.x + self.y * self.y + self.z * self.z)
        if n < EPS:
            return Quat.identity()
        return Quat(self.w / n, self.x / n, self.y / n, self.z / n)

    def __mul__(self, o):
        return Quat(
            self.w * o.w - self.x * o.x - self.y * o.y - self.z * o.z,
            self.w * o.x + self.x * o.w + self.y * o.z - self.z * o.y,
            self.w * o.y - self.x * o.z + self.y * o.w + self.z * o.x,
            self.w * o.z + self.x * o.y - self.y * o.x + self.z * o.w,
        ).normalized()

    def conjugate(self):
        return Quat(self.w, -self.x, -self.y, -self.z)

    def inverse(self):
        q = self.normalized()
        return q.conjugate()

    def rotate(self, v: Vec3) -> Vec3:
        # q * v * q^-1 using the expanded formula
        q = self.normalized()
        u = Vec3(q.x, q.y, q.z)
        return v * (q.w * q.w - u.dot(u)) + u * (2.0 * u.dot(v)) + u.cross(v) * (2.0 * q.w)

    def to_euler(self):
        """XYZ intrinsic euler angles in radians."""
        q = self.normalized()
        sinr_cosp = 2.0 * (q.w * q.x + q.y * q.z)
        cosr_cosp = 1.0 - 2.0 * (q.x * q.x + q.y * q.y)
        roll = math.atan2(sinr_cosp, cosr_cosp)

        sinp = 2.0 * (q.w * q.y - q.z * q.x)
        pitch = math.asin(clamp(sinp, -1.0, 1.0)) if abs(sinp) < 1 else math.copysign(math.pi / 2, sinp)

        siny_cosp = 2.0 * (q.w * q.z + q.x * q.y)
        cosy_cosp = 1.0 - 2.0 * (q.y * q.y + q.z * q.z)
        yaw = math.atan2(siny_cosp, cosy_cosp)
        return (roll, pitch, yaw)

    def to_tuple(self):
        return (self.w, self.x, self.y, self.z)

    @staticmethod
    def identity():
        return Quat(1.0, 0.0, 0.0, 0.0)

    @staticmethod
    def from_euler(roll, pitch, yaw):
        cr, sr = math.cos(roll / 2), math.sin(roll / 2)
        cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
        cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
        return Quat(
            cr * cp * cy + sr * sp * sy,
            sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
        ).normalized()

    @staticmethod
    def from_axis_angle(axis: Vec3, angle):
        axis = axis.normalized()
        if axis.length() < EPS:
            return Quat.identity()
        h = angle * 0.5
        s = math.sin(h)
        return Quat(math.cos(h), axis.x * s, axis.y * s, axis.z * s).normalized()

    @staticmethod
    def shortest_arc(a: Vec3, b: Vec3):
        """Quaternion rotating unit vector a onto unit vector b (shortest way)."""
        a = a.normalized()
        b = b.normalized()
        d = clamp(a.dot(b), -1.0, 1.0)
        if d < -1.0 + 1.0e-8:
            # 180 degrees: pick any axis orthogonal to a
            helper = Vec3(0.0, 1.0, 0.0) if abs(a.y) < 0.9 else Vec3(1.0, 0.0, 0.0)
            axis = a.cross(helper).normalized()
            return Quat(0.0, axis.x, axis.y, axis.z)
        axis = a.cross(b)
        # w = 1 + d keeps the small-angle case numerically stable: the
        # rotation magnitude stays proportional to the axis length instead of
        # collapsing to identity once d rounds near 1.
        return Quat(1.0 + d, axis.x, axis.y, axis.z).normalized()

    def slerp(self, o, t):
        q0 = self.normalized()
        q1 = o.normalized()
        d = clamp(
            q0.w * q1.w + q0.x * q1.x + q0.y * q1.y + q0.z * q1.z, -1.0, 1.0
        )
        if d < 0.0:
            q1 = Quat(-q1.w, -q1.x, -q1.y, -q1.z)
            d = -d
        if d > 1.0 - 1.0e-6:
            return Quat(
                q0.w + (q1.w - q0.w) * t,
                q0.x + (q1.x - q0.x) * t,
                q0.y + (q1.y - q0.y) * t,
                q0.z + (q1.z - q0.z) * t,
            ).normalized()
        theta = math.acos(d)
        s0 = math.sin((1.0 - t) * theta) / math.sin(theta)
        s1 = math.sin(t * theta) / math.sin(theta)
        return Quat(
            q0.w * s0 + q1.w * s1,
            q0.x * s0 + q1.x * s1,
            q0.y * s0 + q1.y * s1,
            q0.z * s0 + q1.z * s1,
        ).normalized()


@dataclass(frozen=True)
class Transform:
    """Rigid transform: rotation then translation p' = q.rotate(v) + p."""
    p: Vec3
    q: Quat

    @staticmethod
    def identity():
        return Transform(Vec3(), Quat.identity())

    def __mul__(self, o: "Transform"):
        return Transform(
            self.q.rotate(o.p) + self.p,
            self.q * o.q,
        )

    def inverse(self):
        qi = self.q.inverse()
        return Transform(qi.rotate(-self.p), qi)

    def transform_point(self, v: Vec3) -> Vec3:
        return self.q.rotate(v) + self.p

    def transform_dir(self, v: Vec3) -> Vec3:
        return self.q.rotate(v)

    def to_tuple(self):
        return (self.p.to_tuple(), self.q.to_tuple())


def euler_delta_magnitude(q: Quat) -> float:
    """Scalar rotation magnitude of a quaternion in radians."""
    q = q.normalized()
    return 2.0 * math.acos(clamp(abs(q.w), 0.0, 1.0))
