"""Headless application core shared by the GUI server and the demo runner.

No networking or DOM code lives here; every action returns plain data so the
same logic is exercised by unit tests, the headless report and the browser.
"""
from __future__ import annotations

import copy
import math
from typing import Dict, List, Optional

from .camera import Camera, ViewpointBook
from .constraints import Constraint, LimitRotation
from .evaluator import ConstraintStack, EvalReport, fingerprint_worlds, _pose_json
from .frames import FrameTimeline
from .math3d import Quat, Transform, Vec3
from .reference import reference_evaluate
from .renderer import SvgRenderer
from .scenarios import SCENARIOS
from .skeleton import Skeleton

_POSE_TOL = 1.0e-7


def _poses_close(a, b, tol=_POSE_TOL):
    """Compare rounded pose payloads numerically instead of by identity."""
    if len(a) != len(b):
        return False
    for sub_a, sub_b in zip(a, b):
        if len(sub_a) != len(sub_b):
            return False
        for x, y in zip(sub_a, sub_b):
            if abs(x - y) > tol:
                return False
    return True


class RigApp:
    def __init__(self):
        self.skeleton = Skeleton.paper_three_joints()
        self.timeline = FrameTimeline.demo_frames(self.skeleton)
        self.stack = ConstraintStack(self.skeleton)
        SCENARIOS["mixed"](self.stack)
        self.book = ViewpointBook.default_book()
        self.camera = self.book.restore("paper_observation")
        self.mode = "strict"
        self.last_report: Optional[EvalReport] = None
        self.last_input_locals: Optional[Dict[str, Transform]] = None
        self.last_step_snapshots: List[dict] = []

    # ------------------------------------------------------------- scenario
    def load_scenario(self, key):
        if key not in SCENARIOS:
            raise KeyError(key)
        SCENARIOS[key](self.stack)
        # Re-apply the current frame so constraint input matches the timeline
        # after the scenario builder reset the skeleton to rest.
        if self.timeline.current_id is not None:
            self.timeline.apply_frame(self.timeline.current_id)
        self.last_report = None
        self.last_step_snapshots = []

    def scenario_names(self):
        return sorted(SCENARIOS)

    # ------------------------------------------------------------- frames
    def scrub(self, frame_id) -> EvalReport:
        direction = self.timeline.scrub(frame_id)
        return self.evaluate(direction=direction)

    def step_frame(self, delta) -> Optional[EvalReport]:
        direction = self.timeline.step(delta)
        if direction is None:
            return self.last_report
        return self.evaluate(direction=direction)

    def evaluate(self, direction: Optional[str] = None,
                 use_cache: bool = True) -> EvalReport:
        if direction is None:
            direction = self.timeline.last_direction
        # Re-apply the frame input unless the latest action was an interactive
        # drag, so repeated evaluations key off identical input world poses and
        # a legitimate cache hit is possible instead of drifting on outputs.
        if self.timeline.current_id is not None and direction != "drag":
            self.timeline.apply_frame(self.timeline.current_id)
            self.timeline.last_direction = direction
        # Capture the pre-constraint input so the independent oracle can
        # re-derive the same run even after the skeleton holds the outputs.
        self.last_input_locals = {
            name: Transform(bone.local.p, bone.local.q)
            for name, bone in self.skeleton.bones.items()
        }
        report = self.stack.evaluate(
            mode=self.mode,
            frame_id=self.timeline.current_id,
            scrub_direction=direction,
            use_cache=use_cache,
        )
        self.last_report = report
        if report.ok:
            self.last_step_snapshots = self._build_step_snapshots(report)
        else:
            self.last_step_snapshots = []
        return report

    def re_evaluate_no_cache(self) -> EvalReport:
        """Fresh recompute from the same input frame, bypassing the cache."""
        self.timeline.apply_frame(self.timeline.current_id)
        self.last_input_locals = {
            name: Transform(bone.local.p, bone.local.q)
            for name, bone in self.skeleton.bones.items()
        }
        report = self.stack.evaluate(
            mode=self.mode,
            frame_id=self.timeline.current_id,
            scrub_direction=self.timeline.last_direction,
            use_cache=False,
        )
        self.last_report = report
        if report.ok:
            self.last_step_snapshots = self._build_step_snapshots(report)
        return report

    # ------------------------------------------------------------- stack ops
    def reorder(self, ordered_names: List[str]):
        if sorted(ordered_names) != sorted(self.stack.names()):
            raise ValueError("reorder must keep the same constraint set")
        by_name = {c.name: c for c in self.stack.constraints}
        self.stack.constraints = [by_name[n] for n in ordered_names]
        self.stack._bump()

    def move_constraint(self, name, new_index):
        self.stack.move(name, new_index)

    def swap_constraints(self, a, b):
        self.stack.swap(a, b)

    def set_mode(self, mode):
        if mode not in ("strict", "soft", "iterative"):
            raise ValueError(mode)
        self.mode = mode

    def set_influence(self, name, value):
        self.stack.get(name).influence = max(0.0, min(1.0, value))
        self.stack._bump()

    def set_enabled(self, name, enabled):
        self.stack.set_enabled(name, enabled)

    # ------------------------------------------------------------- head drag
    def drag_head(self, screen_x, screen_y, frame_width, frame_height):
        """Project a screen drag onto the head's current orbit plane and set
        the paper_head *input* local rotation accordingly."""
        cam = self._aligned_camera(frame_width, frame_height)
        origin, ray = cam.unproject_ray(screen_x, screen_y)
        head_world = self.skeleton.world_pose("paper_head").p
        normal = (cam.eye() - cam.target).normalized()
        # ray = origin + t * d, plane through head with camera-facing normal
        denom = ray.dot(normal)
        if abs(denom) < 1.0e-9:
            return None
        t = (head_world - origin).dot(normal) / denom
        hit = origin + ray * t
        root_world = self.skeleton.world_pose("paper_root")
        rest_dir = root_world.q.rotate(Vec3(0.0, 1.0, 0.0)).normalized()
        new_dir = (hit - root_world.p)
        if new_dir.length() < 1.0e-6:
            return None
        new_dir = new_dir.normalized()
        delta_world = Quat.shortest_arc(rest_dir, new_dir)
        local_q = root_world.q.inverse() * delta_world * root_world.q
        local_t = self.skeleton.bones["paper_head"].local
        self.skeleton.set_local(
            "paper_head",
            Transform(local_t.p, local_q),
        )
        self.timeline.last_direction = "drag"
        return self.evaluate(direction="drag")

    def nudge_head(self, d_roll, d_pitch):
        """Keyboard/headless-friendly head adjustment in local euler space."""
        local = self.skeleton.bones["paper_head"].local
        r, p, y = local.q.to_euler()
        new_q = Quat.from_euler(r + d_roll, p + d_pitch, y)
        self.skeleton.set_local(
            "paper_head", Transform(local.p, new_q)
        )
        self.timeline.last_direction = "drag"
        return self.evaluate(direction="drag")

    def _aligned_camera(self, width, height) -> Camera:
        d = self.camera.to_dict()
        d["width"], d["height"] = width, height
        return Camera.from_dict(d)

    # ------------------------------------------------------------- viewpoints
    def save_viewpoint(self, name):
        self.book.save(name, self.camera)

    def restore_viewpoint(self, name):
        cam = self.book.restore(name)
        if cam is not None:
            self.camera = cam
        return cam

    def orbit_camera(self, d_az, d_el):
        self.camera.orbit(d_az, d_el)

    def zoom_camera(self, factor):
        self.camera.zoom(factor)

    # ------------------------------------------------------------- snapshots
    def _build_step_snapshots(self, report: EvalReport) -> List[dict]:
        """Rebuild intermediate world poses after each write by replaying the
        recorded calls on a throwaway skeleton, for per-constraint panels."""
        scratch = Skeleton.paper_three_joints()
        if self.timeline.current_id is not None:
            frame = self.timeline.get(self.timeline.current_id)
            scratch.reset_to_rest()
            for n, t in frame.locals.items():
                scratch.set_local(n, Transform(t.p, t.q))
        snaps = []
        seen_per_iter = {}
        for call in report.calls:
            p, q = call.written_world_pose
            world = Transform(Vec3(*p), Quat(*q))
            local = scratch.world_to_local(call.owner, world)
            scratch.set_local(call.owner, local)
            worlds = scratch.world_poses()
            it = call.numbers.get("iteration", 1)
            seen_per_iter[it] = seen_per_iter.get(it, 0) + 1
            snaps.append({
                "name": call.name,
                "owner": call.owner,
                "targets": call.targets,
                "iteration": it,
                "step_in_iteration": seen_per_iter[it],
                "worlds": {n: _pose_json(t) for n, t in worlds.items()},
                "residual_after": call.residual_after,
            })
        return snaps

    def render_svg(self, highlight_owner=None, targets=None, title=""):
        renderer = SvgRenderer(self.camera)
        edges = [e[:2] for e in self.stack.dependency_edges()]
        return renderer.render(
            self.skeleton,
            self.skeleton.world_poses(),
            active_owner=highlight_owner,
            target_bones=targets,
            constraint_edges=edges,
            title=title,
        )

    # ------------------------------------------------------------- oracle
    def reference_check(self) -> dict:
        """Run the independent oracle on the evaluator's exact input.

        The evaluator records the pre-constraint local snapshot of every run
        in ``last_input_locals`` (set before any constraint writes). The oracle
        rebuilds that same input on a scratch skeleton so the displayed output
        is untouched, then independently re-derives the write order and poses.
        """
        if self.last_input_locals is not None:
            input_locals = {
                name: Transform(t.p, t.q)
                for name, t in self.last_input_locals.items()
            }
        else:
            input_locals = {
                name: Transform(bone.rest_local.p, bone.rest_local.q)
                for name, bone in self.skeleton.bones.items()
            }

        scratch = Skeleton.paper_three_joints()
        for name, t in input_locals.items():
            scratch.set_local(name, Transform(t.p, t.q))

        for c in self.stack.constraints:
            c.reset_runtime()
        disconnected_names = []
        if self.last_report is not None:
            disconnected_names = [d["constraint"]
                                   for d in self.last_report.disconnected]
        ref = reference_evaluate(
            scratch, input_locals,
            [c for c in self.stack.constraints if c.enabled],
            disconnected_names=disconnected_names,
        )
        report = self.last_report
        mismatch = None
        if report is not None:
            if bool(report.cycles) != bool(ref.cycles):
                mismatch = {
                    "field": "cycles",
                    "evaluator": report.cycles,
                    "reference": ref.cycles,
                }
            elif not report.cycles:
                eval_order = report.write_order
                if eval_order != ref.write_order:
                    mismatch = {
                        "field": "write_order",
                        "evaluator": eval_order,
                        "reference": ref.write_order,
                    }
                else:
                    for rc, ec in zip(ref.calls, report.calls):
                        if not _poses_close(rc.written_pose,
                                           ec.written_world_pose):
                            mismatch = {
                                "field": f"written_pose:{rc.name}",
                                "reference": rc.written_pose,
                                "evaluator": ec.written_world_pose,
                            }
                            break
        return {
            "feasible": ref.feasible,
            "cycles": ref.cycles,
            "edges": [list(e) for e in ref.edges],
            "write_order": ref.write_order,
            "calls": [
                {
                    "order_index": c.order_index,
                    "name": c.name,
                    "kind": c.kind,
                    "owner": c.owner,
                    "reads": c.reads,
                    "read_poses": c.read_poses,
                    "written_pose": c.written_pose,
                    "residual_before": c.residual_before,
                    "residual_after": c.residual_after,
                }
                for c in ref.calls
            ],
            "final_worlds": ref.final_worlds,
            "reason": ref.reason,
            "matches_evaluator": mismatch is None,
            "mismatch": mismatch,
        }

    # ------------------------------------------------------------- serialize
    def constraint_table(self):
        rows = []
        for i, c in enumerate(self.stack.constraints):
            rows.append({
                "index": i,
                "name": c.name,
                "kind": c.kind,
                "owner": c.owner,
                "targets": c.describe_targets(),
                "reads": sorted(c.reads()),
                "writes": sorted(c.writes()),
                "influence": c.influence,
                "enabled": c.enabled,
                "soft": c.soft,
                "disconnected": c.disconnected,
                "params": c.params_text(),
            })
        return rows

    def state(self) -> dict:
        report = self.last_report
        return {
            "scenario_modes": self.scenario_names(),
            "mode": self.mode,
            "frame_id": self.timeline.current_id,
            "frame_ids": self.timeline.frame_ids(),
            "scrub_direction": self.timeline.last_direction,
            "constraints": self.constraint_table(),
            "cycles": self.stack.find_cycles(),
            "same_bone_writers": self.stack.same_bone_writers(),
            "dependency_edges": [[s, d] for s, d, _ in
                                 self.stack.dependency_edges()],
            "viewpoints": self.book.names(),
            "camera": self.camera.to_dict(),
            "input_fingerprint": fingerprint_worlds(
                self._input_worlds()
            ),
            "svg": self.render_svg(
                title=f"帧 {self.timeline.current_id} · 模式 {self.mode}"
            ),
            "report": report.to_dict() if report else None,
            "cache_audit": list(self.stack.cache_audit),
            "step_snapshots": self.last_step_snapshots,
        }

    def _input_worlds(self):
        scratch = Skeleton.paper_three_joints()
        if self.timeline.current_id is not None:
            frame = self.timeline.get(self.timeline.current_id)
            for n, t in frame.locals.items():
                scratch.set_local(n, Transform(t.p, t.q))
        return scratch.world_poses()
