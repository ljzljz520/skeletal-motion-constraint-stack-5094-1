"""Skeleton model for the three linked paper joints.

Bones store *local* rest and animated transforms. World poses are always
derived through forward kinematics so there is no persistent world-pose cache
that a constraint evaluation could silently reuse.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .math3d import Quat, Transform, Vec3


@dataclass
class Bone:
    name: str
    parent: Optional[str]
    rest_local: Transform
    local: Transform
    length: float = 1.0
    meta: dict = field(default_factory=dict)

    def snapshot_local(self) -> Transform:
        return Transform(self.local.p, self.local.q)


class Skeleton:
    def __init__(self):
        self.bones: Dict[str, Bone] = {}
        self.order: List[str] = []

    # ------------------------------------------------------------------ setup
    def add_bone(self, name, parent, rest_local: Transform, length=1.0, meta=None):
        if name in self.bones:
            raise ValueError(f"duplicate bone {name!r}")
        if parent is not None and parent not in self.bones:
            raise ValueError(f"unknown parent {parent!r}")
        self.bones[name] = Bone(
            name=name,
            parent=parent,
            rest_local=Transform(rest_local.p, rest_local.q),
            local=Transform(rest_local.p, rest_local.q),
            length=length,
            meta=dict(meta or {}),
        )
        self.order.append(name)
        return self

    def chain_depth(self, name) -> int:
        depth = 0
        b = self.bones[name]
        while b.parent is not None:
            depth += 1
            b = self.bones[b.parent]
        return depth

    def children(self, name) -> List[str]:
        return [n for n in self.order if self.bones[n].parent == name]

    # ------------------------------------------------------------- evaluation
    def reset_to_rest(self):
        for b in self.bones.values():
            b.local = Transform(b.rest_local.p, b.rest_local.q)

    def set_local(self, name, t: Transform):
        self.bones[name].local = Transform(t.p, t.q)

    def world_poses(self) -> Dict[str, Transform]:
        """Pure FK: recompute every world transform from current local data."""
        out: Dict[str, Transform] = {}
        for name in self.order:
            bone = self.bones[name]
            if bone.parent is None:
                out[name] = Transform(bone.local.p, bone.local.q)
            else:
                out[name] = out[bone.parent] * bone.local
        return out

    def world_pose(self, name) -> Transform:
        return self.world_poses()[name]

    def to_world_local(self, name, local_t: Transform) -> Transform:
        """Express a candidate local transform of `name` as a world transform."""
        bone = self.bones[name]
        if bone.parent is None:
            return Transform(local_t.p, local_t.q)
        parent_world = self.world_pose(bone.parent)
        return parent_world * local_t

    def world_to_local(self, name, world_t: Transform) -> Transform:
        bone = self.bones[name]
        if bone.parent is None:
            return Transform(world_t.p, world_t.q)
        parent_world = self.world_pose(bone.parent)
        return parent_world.inverse() * world_t

    def head_tail(self, name, worlds: Dict[str, Transform]):
        """Return (head, tail) world positions for a bone."""
        bone = self.bones[name]
        head = worlds[name].p
        tail_dir = worlds[name].q.rotate(Vec3(0.0, 1.0, 0.0))
        return head, head + tail_dir * bone.length

    def snapshot(self) -> Dict[str, Transform]:
        return {n: Transform(b.local.p, b.local.q) for n, b in self.bones.items()}

    def restore(self, snap: Dict[str, Transform]):
        for n, t in snap.items():
            self.bones[n].local = Transform(t.p, t.q)

    # ------------------------------------------------------------- fixture
    @staticmethod
    def paper_three_joints():
        """Three connected paper joints: paper_root -> paper_head -> paper_ribbon.

        Rest pose points straight up along +Y. Each joint is one unit long.
        """
        skel = Skeleton()
        skel.add_bone(
            "paper_root", None,
            Transform(Vec3(0.0, 0.0, 0.0), Quat.identity()),
            length=1.0, meta={"label": "纸关节·根"},
        )
        skel.add_bone(
            "paper_head", "paper_root",
            Transform(Vec3(0.0, 1.0, 0.0), Quat.identity()),
            length=1.0, meta={"label": "纸关节·头部"},
        )
        skel.add_bone(
            "paper_ribbon", "paper_head",
            Transform(Vec3(0.0, 1.0, 0.0), Quat.identity()),
            length=0.9, meta={"label": "纸关节·饰带"},
        )
        return skel
