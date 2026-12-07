"""Orbit camera with named, recoverable observation viewpoints."""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Dict, Optional, Tuple

from .math3d import Vec3


@dataclass
class Camera:
    azimuth: float      # radians around +Y
    elevation: float    # radians above horizon
    distance: float
    target: Vec3
    width: int = 720
    height: int = 520
    fov: float = 35.0

    def eye(self) -> Vec3:
        ce = math.cos(self.elevation)
        return self.target + Vec3(
            self.distance * ce * math.sin(self.azimuth),
            self.distance * math.sin(self.elevation),
            self.distance * ce * math.cos(self.azimuth),
        )

    def _basis(self):
        eye = self.eye()
        forward = (self.target - eye).normalized()
        up = Vec3(0.0, 1.0, 0.0)
        right = forward.cross(up).normalized()
        cam_up = right.cross(forward).normalized()
        return eye, right, cam_up, forward

    def project(self, p: Vec3) -> Tuple[float, float, float]:
        eye, right, cam_up, forward = self._basis()
        rel = p - eye
        z = rel.dot(forward)
        if z <= 1.0e-6:
            return (float("nan"), float("nan"), z)
        scale = (self.height * 0.5) / (math.tan(math.radians(self.fov) * 0.5) * z)
        x = self.width * 0.5 + rel.dot(right) * scale
        y = self.height * 0.5 - rel.dot(cam_up) * scale
        return x, y, z

    def unproject_ray(self, sx: float, sy: float) -> Tuple[Vec3, Vec3]:
        """Return ray origin and unit direction for a screen point."""
        eye, right, cam_up, forward = self._basis()
        scale = math.tan(math.radians(self.fov) * 0.5)
        nx = (sx - self.width * 0.5) / (self.height * 0.5) * scale
        ny = (self.height * 0.5 - sy) / (self.height * 0.5) * scale
        direction = (forward + right * nx + cam_up * ny).normalized()
        return eye, direction

    def orbit(self, d_az, d_el):
        self.azimuth += d_az
        self.elevation = max(-1.45, min(1.45, self.elevation + d_el))

    def zoom(self, factor):
        self.distance = max(2.0, min(20.0, self.distance * factor))

    def pan(self, dx, dy):
        eye, right, cam_up, _, _ = self._basis()
        move = right * (-dx * self.distance * 0.0015) + \
            cam_up * (dy * self.distance * 0.0015)
        self.target = self.target + move

    def to_dict(self):
        d = asdict(self)
        d["target"] = [self.target.x, self.target.y, self.target.z]
        return d

    @staticmethod
    def from_dict(d) -> "Camera":
        return Camera(
            azimuth=d["azimuth"], elevation=d["elevation"],
            distance=d["distance"],
            target=Vec3(*d["target"]),
            width=d.get("width", 720), height=d.get("height", 520),
            fov=d.get("fov", 35.0),
        )


class ViewpointBook:
    """Named camera presets; the paper-rig observation point can be restored."""

    def __init__(self):
        self.presets: Dict[str, dict] = {}

    def save(self, name, camera: Camera):
        self.presets[name] = camera.to_dict()

    def restore(self, name) -> Optional[Camera]:
        if name not in self.presets:
            return None
        return Camera.from_dict(self.presets[name])

    def names(self):
        return sorted(self.presets)

    @staticmethod
    def default_book() -> "ViewpointBook":
        book = ViewpointBook()
        book.save("paper_observation", Camera(
            azimuth=math.radians(35.0),
            elevation=math.radians(18.0),
            distance=6.2,
            target=Vec3(0.0, 1.15, 0.0),
        ))
        book.save("front", Camera(
            azimuth=0.0, elevation=0.0, distance=6.0,
            target=Vec3(0.0, 1.1, 0.0),
        ))
        book.save("side", Camera(
            azimuth=math.radians(90.0), elevation=0.0, distance=6.0,
            target=Vec3(0.0, 1.1, 0.0),
        ))
        book.save("top", Camera(
            azimuth=0.0, elevation=math.radians(80.0), distance=6.0,
            target=Vec3(0.0, 1.1, 0.0),
        ))
        return book
