"""Constraint-stack evaluator.

Responsibilities required by the project brief:

* ordered constraint stack with re-orderable entries;
* dependency graph over bones with cycle localisation *before* any write;
* two policies when constraints rewrite the same bone / form a ring:
  break the soft constraint or run an iterative Gauss-Seidel solve, with
  residual convergence history (or an explicit infeasibility verdict);
* world-pose read/write traces for every constraint call, so cache reuse can
  never be mistaken for a fresh evaluation;
* a result cache keyed by the *input* world-pose fingerprint plus stack order;
  every hit/miss is audited and hits are independently re-derived in tests.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .constraints import Constraint, LimitRotation
from .math3d import Quat, Transform, Vec3

TOLERANCE = 1.0e-6
MAX_ITERATIONS = 64


# --------------------------------------------------------------------- traces
@dataclass
class CallTrace:
    index: int
    name: str
    kind: str
    owner: str
    targets: List[str]
    reads_bones: List[str]
    write_bone: str
    read_world_poses: Dict[str, list]
    written_world_pose: list
    residual_before: float
    residual_after: float
    influence: float
    soft: bool
    disconnected: bool
    note: str
    numbers: dict

    def to_dict(self):
        return {
            "index": self.index,
            "name": self.name,
            "kind": self.kind,
            "owner": self.owner,
            "targets": self.targets,
            "reads_bones": self.reads_bones,
            "write_bone": self.write_bone,
            "read_world_poses": self.read_world_poses,
            "written_world_pose": self.written_world_pose,
            "residual_before": self.residual_before,
            "residual_after": self.residual_after,
            "influence": self.influence,
            "soft": self.soft,
            "disconnected": self.disconnected,
            "note": self.note,
            "numbers": self.numbers,
        }


@dataclass
class EvalReport:
    ok: bool
    mode: str
    frame_id: Optional[int]
    scrub_direction: str
    cycles: List[List[str]]
    disconnected: List[dict]
    calls: List[CallTrace]
    iterations: int
    residual_history: List[float]
    final_max_residual: float
    feasible: bool
    infeasibility: Optional[dict]
    cache_event: str
    cache_key: str
    input_fingerprint: str
    final_world_poses: Dict[str, list]
    write_order: List[str]
    dependency_edges: List[List[str]]
    message: str

    def to_dict(self):
        return {
            "ok": self.ok,
            "mode": self.mode,
            "frame_id": self.frame_id,
            "scrub_direction": self.scrub_direction,
            "cycles": self.cycles,
            "disconnected": self.disconnected,
            "calls": [c.to_dict() for c in self.calls],
            "iterations": self.iterations,
            "residual_history": self.residual_history,
            "final_max_residual": self.final_max_residual,
            "feasible": self.feasible,
            "infeasibility": self.infeasibility,
            "cache_event": self.cache_event,
            "cache_key": self.cache_key,
            "input_fingerprint": self.input_fingerprint,
            "final_world_poses": self.final_world_poses,
            "write_order": self.write_order,
            "dependency_edges": self.dependency_edges,
            "message": self.message,
        }


def _pose_json(t: Transform) -> list:
    return [
        [round(t.p.x, 8), round(t.p.y, 8), round(t.p.z, 8)],
        [round(t.q.w, 8), round(t.q.x, 8), round(t.q.y, 8), round(t.q.z, 8)],
    ]


def fingerprint_worlds(worlds: Dict[str, Transform]) -> str:
    payload = json.dumps(
        {n: _pose_json(t) for n, t in sorted(worlds.items())},
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------- stack
class ConstraintStack:
    def __init__(self, skeleton):
        self.skeleton = skeleton
        self.constraints: List[Constraint] = []
        self._version = 0
        self.cache = {}
        self.cache_audit: List[dict] = []

    # ------------------------------------------------------------- editing
    def add(self, constraint: Constraint, index: Optional[int] = None):
        if constraint.owner not in self.skeleton.bones:
            raise ValueError(f"unknown owner bone {constraint.owner!r}")
        for r in constraint.reads():
            if r not in self.skeleton.bones:
                raise ValueError(f"constraint {constraint.name!r} reads unknown bone {r!r}")
        if index is None:
            self.constraints.append(constraint)
        else:
            self.constraints.insert(index, constraint)
        self._bump()
        return constraint

    def remove(self, name):
        before = len(self.constraints)
        self.constraints = [c for c in self.constraints if c.name != name]
        if len(self.constraints) != before:
            self._bump()

    def move(self, name, new_index):
        names = [c.name for c in self.constraints]
        old_index = names.index(name)
        c = self.constraints.pop(old_index)
        self.constraints.insert(new_index, c)
        self._bump()

    def swap(self, name_a, name_b):
        names = [c.name for c in self.constraints]
        ia, ib = names.index(name_a), names.index(name_b)
        self.constraints[ia], self.constraints[ib] = self.constraints[ib], self.constraints[ia]
        self._bump()

    def get(self, name) -> Constraint:
        for c in self.constraints:
            if c.name == name:
                return c
        raise KeyError(name)

    def _bump(self):
        self._version += 1
        self.cache.clear()

    @property
    def version(self):
        return self._version

    def names(self):
        return [c.name for c in self.constraints]

    def set_enabled(self, name, enabled):
        self.get(name).enabled = enabled
        self._bump()

    def clear_cache(self):
        self.cache.clear()

    # --------------------------------------------------------- dependency map
    def active_constraints(self) -> List[Constraint]:
        return [c for c in self.constraints if c.enabled]

    def dependency_edges(self) -> List[Tuple[str, str, Constraint]]:
        """Edges target_bone -> owner_bone (data flows target to writer)."""
        edges = []
        for c in self.active_constraints():
            if c.disconnected:
                continue
            for src in sorted(c.reads()):
                if src != c.owner:
                    edges.append((src, c.owner, c))
        return edges

    def find_cycles(self) -> List[List[str]]:
        """DFS three-colour cycle localisation over bones."""
        adj: Dict[str, Set[str]] = {}
        for src, dst, _ in self.dependency_edges():
            adj.setdefault(src, set()).add(dst)
        color: Dict[str, int] = {}
        stack: List[str] = []
        cycles: List[List[str]] = []
        seen_cycles: Set[Tuple[str, ...]] = set()

        def visit(node):
            color[node] = 1
            stack.append(node)
            for nxt in sorted(adj.get(node, ())):
                if color.get(nxt, 0) == 0:
                    visit(nxt)
                elif color.get(nxt) == 1:
                    idx = stack.index(nxt)
                    cyc = stack[idx:] + [nxt]
                    key = tuple(sorted(cyc[:-1]))
                    if key not in seen_cycles:
                        seen_cycles.add(key)
                        cycles.append(cyc)
            stack.pop()
            color[node] = 2

        for bone in sorted(self.skeleton.bones):
            if color.get(bone, 0) == 0:
                visit(bone)
        return cycles

    def same_bone_writers(self) -> Dict[str, List[str]]:
        writers: Dict[str, List[str]] = {}
        for c in self.active_constraints():
            writers.setdefault(c.owner, []).append(c.name)
        return {b: ns for b, ns in writers.items() if len(ns) > 1}

    # ------------------------------------------------------------- soft cut
    def _plan_soft_disconnects(self, cycles: List[List[str]]) -> List[dict]:
        """Cut soft constraints participating in cycles; hard rings are fatal."""
        cut = []
        cycle_bones = {b for cyc in cycles for b in cyc}
        for c in self.active_constraints():
            if not c.soft:
                continue
            touches = c.owner in cycle_bones or bool(c.reads() & cycle_bones)
            if touches:
                c.disconnected = True
                c.disconnect_reason = "soft constraint disconnected to break dependency ring"
                cut.append({
                    "constraint": c.name,
                    "owner": c.owner,
                    "reason": c.disconnect_reason,
                })
        return cut

    def _plan_contention_disconnects(self) -> List[dict]:
        """When several writers target one bone in soft mode, keep the first
        hard writer (or first entry) and disconnect later soft writers."""
        cut = []
        for bone, names in self.same_bone_writers().items():
            kept = None
            for c in self.active_constraints():
                if c.owner == bone and c.name in names:
                    if kept is None:
                        kept = c.name
                        continue
                    if c.soft:
                        c.disconnected = True
                        c.disconnect_reason = (
                            f"soft writer disconnected; {kept!r} owns bone {bone!r}"
                        )
                        cut.append({
                            "constraint": c.name,
                            "owner": bone,
                            "reason": c.disconnect_reason,
                        })
        return cut

    # ------------------------------------------------------------- cache key
    def _cache_key(self, mode, frame_id, scrub_direction, fingerprint, order_tag):
        raw = json.dumps({
            "version": self._version,
            "mode": mode,
            "frame": frame_id,
            "direction": scrub_direction,
            "fp": fingerprint,
            "order": order_tag,
        }, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]

    # ------------------------------------------------------------- evaluation
    def evaluate(self, mode="strict", frame_id=None, scrub_direction="forward",
                 tolerance=TOLERANCE, max_iterations=MAX_ITERATIONS,
                 use_cache=True) -> EvalReport:
        """Evaluate the stack.

        mode:
          strict     - refuse any ring (infeasibility report, no writes);
          soft       - disconnect soft constraints to linearise the ring;
          iterative  - Gauss-Seidel relaxation with residual evidence.
        """
        for c in self.constraints:
            c.reset_runtime()

        active = self.active_constraints()
        order_tag = [c.name for c in active]
        base_worlds = self.skeleton.world_poses()
        input_fp = fingerprint_worlds(base_worlds)
        edges = [[s, d] for s, d, _ in self.dependency_edges()]
        key = self._cache_key(mode, frame_id, scrub_direction, input_fp, order_tag)

        if use_cache and key in self.cache:
            cached = self.cache[key]
            self.cache_audit.append({
                "event": "hit", "key": key, "frame_id": frame_id,
                "direction": scrub_direction, "fingerprint": input_fp,
            })
            report = self._clone_report(cached, key, input_fp, "hit", edges)
            self._apply_report(report)
            return report

        self.cache_audit.append({
            "event": "miss", "key": key, "frame_id": frame_id,
            "direction": scrub_direction, "fingerprint": input_fp,
        })

        cycles = self.find_cycles()
        disconnected: List[dict] = []

        if cycles and mode == "strict":
            report = EvalReport(
                ok=False, mode=mode, frame_id=frame_id,
                scrub_direction=scrub_direction, cycles=cycles,
                disconnected=[], calls=[], iterations=0,
                residual_history=[], final_max_residual=float("inf"),
                feasible=False,
                infeasibility={
                    "reason": "dependency ring located before any write",
                    "cycles": cycles,
                },
                cache_event="miss", cache_key=key, input_fingerprint=input_fp,
                final_world_poses={n: _pose_json(t) for n, t in base_worlds.items()},
                write_order=[], dependency_edges=edges,
                message="循环关系已在生效前定位；strict 模式拒绝求值。",
            )
            self.cache[key] = report
            return report

        if cycles and mode == "soft":
            disconnected.extend(self._plan_soft_disconnects(cycles))
            remaining = self.find_cycles()
            if remaining:
                report = EvalReport(
                    ok=False, mode=mode, frame_id=frame_id,
                    scrub_direction=scrub_direction, cycles=remaining,
                    disconnected=disconnected, calls=[], iterations=0,
                    residual_history=[], final_max_residual=float("inf"),
                    feasible=False,
                    infeasibility={
                        "reason": "ring contains no soft constraint to disconnect",
                        "cycles": remaining,
                    },
                    cache_event="miss", cache_key=key,
                    input_fingerprint=input_fp,
                    final_world_poses={n: _pose_json(t)
                                       for n, t in base_worlds.items()},
                    write_order=[], dependency_edges=edges,
                    message="环上没有可断开的软约束，无法线性化。",
                )
                self.cache[key] = report
                return report
            cycles = []

        if mode == "soft":
            disconnected.extend(self._plan_contention_disconnects())

        runnable = [c for c in active if not c.disconnected]

        if mode == "iterative":
            report = self._run_iterative(
                runnable, key, input_fp, edges, cycles, disconnected,
                frame_id, scrub_direction, tolerance, max_iterations,
            )
        else:
            report = self._run_linear(
                runnable, key, input_fp, edges, cycles, disconnected,
                frame_id, scrub_direction,
            )

        self.cache[key] = report
        self._apply_report(report)
        return report

    # ------------------------------------------------------------- linear
    def _run_linear(self, runnable, key, input_fp, edges, cycles,
                    disconnected, frame_id, direction) -> EvalReport:
        snapshot = self.skeleton.snapshot()
        calls: List[CallTrace] = []
        max_res = 0.0
        for i, c in enumerate(runnable):
            # Full FK recompute before every read: matches the reference
            # oracle's orchestration exactly and avoids incremental drift.
            worlds = self.skeleton.world_poses()
            reads = sorted(c.reads())
            read_poses = {b: _pose_json(worlds[b]) for b in reads}
            result = c.propose(self.skeleton, worlds)
            local = self.skeleton.world_to_local(c.owner, result.proposed_world)
            self.skeleton.set_local(c.owner, local)
            written = _pose_json(result.proposed_world)
            max_res = max(max_res, result.residual_after)
            calls.append(CallTrace(
                index=i, name=c.name, kind=c.kind, owner=c.owner,
                targets=c.describe_targets(), reads_bones=reads,
                write_bone=c.owner, read_world_poses=read_poses,
                written_world_pose=written,
                residual_before=result.residual_before,
                residual_after=result.residual_after,
                influence=c.influence, soft=c.soft,
                disconnected=False, note=result.note,
                numbers=result.numbers,
            ))
        final_worlds = self.skeleton.world_poses()
        self.skeleton.restore(snapshot)
        return EvalReport(
            ok=True, mode="soft" if disconnected else "strict",
            frame_id=frame_id, scrub_direction=direction,
            cycles=cycles, disconnected=disconnected, calls=calls,
            iterations=1, residual_history=[max_res],
            final_max_residual=max_res, feasible=True, infeasibility=None,
            cache_event="miss", cache_key=key, input_fingerprint=input_fp,
            final_world_poses={n: _pose_json(t) for n, t in final_worlds.items()},
            write_order=[c.name for c in calls],
            dependency_edges=edges,
            message=("线性单次求值完成；软约束已断开。" if disconnected
                     else "线性单次求值完成。"),
        )

    # ------------------------------------------------------------- iterative
    def _run_iterative(self, runnable, key, input_fp, edges, cycles,
                       disconnected, frame_id, direction,
                       tolerance, max_iterations) -> EvalReport:
        snapshot = self.skeleton.snapshot()
        history: List[float] = []
        all_calls: List[CallTrace] = []
        feasible = False
        iterations = 0

        def system_residual():
            """Max residual of every runnable constraint against one shared
            end-of-sweep pose. This exposes contradictory constraints that
            sequential Gauss-Seidel writes would otherwise hide, because each
            writer only reports its own post-write residual."""
            worlds = self.skeleton.world_poses()
            worst_name, worst_val = None, 0.0
            for c in runnable:
                if isinstance(c, LimitRotation):
                    val = c.violation_local(self.skeleton, worlds[c.owner])
                else:
                    val = c.residual(worlds)
                if val > worst_val:
                    worst_val, worst_name = val, c.name
            return worst_val, worst_name

        for it in range(1, max_iterations + 1):
            iterations = it
            for i, c in enumerate(runnable):
                worlds = self.skeleton.world_poses()
                reads = sorted(c.reads())
                read_poses = {b: _pose_json(worlds[b]) for b in reads}
                result = c.propose(self.skeleton, worlds)
                local = self.skeleton.world_to_local(c.owner, result.proposed_world)
                self.skeleton.set_local(c.owner, local)
                all_calls.append(CallTrace(
                    index=(it - 1) * len(runnable) + i,
                    name=c.name, kind=c.kind, owner=c.owner,
                    targets=c.describe_targets(), reads_bones=reads,
                    write_bone=c.owner, read_world_poses=read_poses,
                    written_world_pose=_pose_json(result.proposed_world),
                    residual_before=result.residual_before,
                    residual_after=result.residual_after,
                    influence=c.influence, soft=c.soft,
                    disconnected=False, note=result.note,
                    numbers={**result.numbers, "iteration": it},
                ))
            sys_val, worst_name = system_residual()
            history.append(sys_val)
            if sys_val <= tolerance:
                feasible = True
                break

        final_worlds = self.skeleton.world_poses()
        final_snapshot = {n: Transform(t.p, t.q) for n, t in final_worlds.items()}
        self.skeleton.restore(snapshot)

        infeasibility = None
        if not feasible:
            tail = history[min(len(history), 4):]
            plateau = (max(tail) - min(tail)) <= max(1.0e-9, 1.0e-3 * abs(history[-1]))
            infeasibility = {
                "reason": "system residual plateau above tolerance",
                "iterations": iterations,
                "tolerance": tolerance,
                "final_system_residual": history[-1],
                "plateau": plateau,
                "worst_constraint": worst_name,
                "evidence": (
                    "所有约束在同一最终姿势下的系统残差形成平台且高于容差，"
                    "说明约束目标互相矛盾，当前次序下不可行。"
                ),
            }

        return EvalReport(
            ok=feasible, mode="iterative", frame_id=frame_id,
            scrub_direction=direction, cycles=cycles,
            disconnected=disconnected, calls=all_calls,
            iterations=iterations, residual_history=history,
            final_max_residual=history[-1], feasible=feasible,
            infeasibility=infeasibility, cache_event="miss",
            cache_key=key, input_fingerprint=input_fp,
            final_world_poses={n: _pose_json(t)
                               for n, t in final_snapshot.items()},
            write_order=[c.name for c in runnable],
            dependency_edges=edges,
            message=(f"迭代 {iterations} 次后系统残差收敛至 {history[-1]:.2e}。"
                     if feasible else
                     f"迭代 {iterations} 次系统残差仍为 {history[-1]:.2e}，判定不可行。"),
        )

    # ------------------------------------------------------------- apply
    def _apply_report(self, report: EvalReport):
        """Re-apply a report's final world poses onto the skeleton."""
        for name, payload in report.final_world_poses.items():
            p, q = payload
            world = Transform(Vec3(*p), Quat(*q))
            local = self.skeleton.world_to_local(name, world)
            self.skeleton.set_local(name, local)

    def _clone_report(self, report: EvalReport, key, input_fp, event, edges):
        return EvalReport(
            ok=report.ok, mode=report.mode, frame_id=report.frame_id,
            scrub_direction=report.scrub_direction,
            cycles=[list(c) for c in report.cycles],
            disconnected=[dict(d) for d in report.disconnected],
            calls=list(report.calls), iterations=report.iterations,
            residual_history=list(report.residual_history),
            final_max_residual=report.final_max_residual,
            feasible=report.feasible,
            infeasibility=(dict(report.infeasibility)
                           if report.infeasibility else None),
            cache_event=event, cache_key=key, input_fingerprint=input_fp,
            final_world_poses={n: [list(pp), list(qq)]
                               for n, (pp, qq) in report.final_world_poses.items()},
            write_order=list(report.write_order),
            dependency_edges=edges, message=report.message,
        )
