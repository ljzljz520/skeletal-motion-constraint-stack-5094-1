"""Ready-made constraint scenarios for the three linked paper joints."""
from __future__ import annotations

import math

from .constraints import (
    CopyLocation, CopyRotation, LimitDistance, LimitRotation, TrackTo,
)
from .math3d import Quat, Transform, Vec3


def _clear(stack):
    skel = stack.skeleton
    root = skel.bones.get("paper_root")
    if root is not None:
        root.rest_local = Transform(Vec3(0.0, 0.0, 0.0), root.rest_local.q)
    skel.reset_to_rest()
    for n in list(stack.names()):
        stack.remove(n)


def scenario_mixed(stack):
    """Acyclic mixed stack: orientation + location + rotation limit.

    Every data edge points down the paper chain (root -> head -> ribbon), so
    strict evaluation succeeds while all constraint kinds are represented.
    Two entries still write paper_head so same-bone contention policies are
    exercisable.
    """
    _clear(stack)
    stack.add(CopyRotation(
        name="head_swing_copy", owner="paper_head",
        target="paper_root", influence=0.6,
    ))
    stack.add(LimitRotation(
        name="head_bend_limit", owner="paper_head",
        limits={"x": (-0.6, 0.6), "z": (-0.9, 0.9)},
        influence=1.0,
    ))
    stack.add(CopyRotation(
        name="head_swing_soft", owner="paper_head",
        target="paper_root", influence=0.35, soft=True,
    ))
    stack.add(TrackTo(
        name="ribbon_track_head", owner="paper_ribbon",
        target="paper_head", influence=0.85,
    ))
    stack.add(CopyLocation(
        name="ribbon_follow_head_pos", owner="paper_ribbon",
        target="paper_head", influence=0.3,
    ))
    stack.add(LimitDistance(
        name="ribbon_distance_band", owner="paper_ribbon",
        target="paper_head", min_dist=0.75, max_dist=1.25,
        influence=1.0, soft=True,
    ))


def scenario_mutual_aim(stack):
    """The ring test: head and ribbon aim at each other (both hard)."""
    _clear(stack)
    stack.add(TrackTo(
        name="head_track_ribbon", owner="paper_head",
        target="paper_ribbon", influence=1.0,
    ))
    stack.add(TrackTo(
        name="ribbon_track_head", owner="paper_ribbon",
        target="paper_head", influence=1.0,
    ))


def scenario_mutual_aim_soft(stack):
    """Same ring, but the ribbon-side aim is marked soft and can be cut."""
    scenario_mutual_aim(stack)
    stack.get("ribbon_track_head").soft = True
    stack._bump()


def scenario_mutual_aim_damped(stack):
    """Ring with damped influence: iterative solve needs several passes.

    The skeleton's rest root is nudged slightly off the vertical axis so the
    two bones are never perfectly co-located and the aim residual cannot get
    stuck on a numerical zero-vector plateau.
    """
    skel = stack.skeleton
    root = skel.bones["paper_root"]
    root.rest_local = Transform(Vec3(0.12, 0.0, 0.0), root.rest_local.q)
    root.local = Transform(root.rest_local.p, root.rest_local.q)
    _clear(stack)
    stack.add(TrackTo(
        name="head_track_ribbon", owner="paper_head",
        target="paper_ribbon", influence=0.5,
    ))
    stack.add(TrackTo(
        name="ribbon_track_head", owner="paper_ribbon",
        target="paper_head", influence=0.5,
    ))


def scenario_same_bone_contention(stack):
    """Two writers contend for paper_head with different priorities."""
    _clear(stack)
    stack.add(CopyRotation(
        name="head_copy_root", owner="paper_head",
        target="paper_root", influence=1.0,
    ))
    stack.add(CopyRotation(
        name="head_copy_ribbon_soft", owner="paper_head",
        target="paper_ribbon", influence=1.0, soft=True,
    ))
    stack.add(LimitRotation(
        name="head_bend_limit", owner="paper_head",
        limits={"z": (-0.75, 0.75)}, influence=1.0,
    ))


SCENARIOS = {
    "mixed": scenario_mixed,
    "mutual_aim": scenario_mutual_aim,
    "mutual_aim_soft": scenario_mutual_aim_soft,
    "mutual_aim_damped": scenario_mutual_aim_damped,
    "same_bone": scenario_same_bone_contention,
}
