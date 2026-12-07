"""Independent reference oracle.

This module deliberately does **not** import the evaluator. Given the same
skeleton input and the same ordered constraint list it re-derives:

  1. the dependency edges and ring location;
  2. the expected write order;
  3. the world pose each constraint reads and writes;
  4. per-constraint residuals.

Tests compare the evaluator's trace against these reference values. The two
implementations share only the math primitives and the constraint parameter
data; the orchestration logic is written independently here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .math3d import Quat, Transform, Vec3
from .constraints import LimitRotation


def _round_pose(t: Transform) -> list:
    return [
        [round(t.p.x, 8), round(t.p.y, 8), round(t.p.z, 8)],
        [round(t.q.w, 8), round(t.q.x, 8), round(t.q.y, 8), round(t.q.z, 8)],
    ]


@dataclass
class ReferenceCall:
    order_index: int
    name: str
    kind: str
    owner: str
    reads: List[str]
    read_poses: Dict[str, list]
    written_pose: list
    residual_before: float
    residual_after: float


@dataclass
class ReferenceResult:
    cycles: List[List[str]]
    edges: List[Tuple[str, str]]
    write_order: List[str]
    calls: List[ReferenceCall]
    final_worlds: Dict[str, list]
    feasible: bool
    reason: str


def _forward_kinematics(skeleton, locals_override: Dict[str, Transform]
                        ) -> Dict[str, Transform]:
    worlds: Dict[str, Transform] = {}
    for name in skeleton.order:
        bone = skeleton.bones[name]
        local = locals_override.get(name, bone.rest_local)
        if bone.parent is None:
            worlds[name] = Transform(local.p, local.q)
        else:
            worlds[name] = worlds[bone.parent] * local
    return worlds


def _parent_world(skeleton, name, worlds) -> Transform:
    parent = skeleton.bones[name].parent
    return worlds[parent] if parent else Transform.identity()


def reference_dependency_graph(skeleton, constraints) -> Tuple[list, List[List[str]]]:
    edges = []
    adj: Dict[str, List[str]] = {}
    for c in constraints:
        if not c.enabled:
            continue
        for src in sorted(c.reads()):
            if src != c.owner:
                edges.append((src, c.owner))
                adj.setdefault(src, []).append(c.owner)

    color = {n: 0 for n in skeleton.order}
    stack: List[str] = []
    rings: List[List[str]] = []
    ring_keys = set()

    def dfs(node):
        color[node] = 1
        stack.append(node)
        for nxt in sorted(adj.get(node, [])):
            if color[nxt] == 0:
                dfs(nxt)
            elif color[nxt] == 1:
                k = stack.index(nxt)
                ring = stack[k:] + [nxt]
                key = tuple(sorted(ring[:-1]))
                if key not in ring_keys:
                    ring_keys.add(key)
                    rings.append(ring)
        stack.pop()
        color[node] = 2

    for n in skeleton.order:
        if color[n] == 0:
            dfs(n)
    return edges, rings


def reference_evaluate(skeleton, input_locals: Dict[str, Transform],
                       constraints, disconnected_names=None) -> ReferenceResult:
    """Single-pass linear semantics; rings make the reference infeasible.

    ``disconnected_names`` mirrors the evaluator's soft-break decision so the
    oracle compares against exactly the constraints that actually ran.
    """
    disconnected_names = set(disconnected_names or ())
    active = [c for c in constraints
              if c.enabled and c.name not in disconnected_names]
    # The ring graph must be built from the constraints that will actually run.
    # Feeding it the full list would resurrect the very ring a soft disconnect
    # was chosen to break, and the oracle would wrongly report infeasibility
    # for a run the evaluator solved.
    edges, rings = reference_dependency_graph(skeleton, active)

    if rings:
        worlds = _forward_kinematics(skeleton, input_locals)
        return ReferenceResult(
            cycles=rings, edges=edges, write_order=[], calls=[],
            final_worlds={n: _round_pose(t) for n, t in worlds.items()},
            feasible=False,
            reason="oracle locates a dependency ring and refuses linear solve",
        )

    # Independent working copy of local transforms.
    locals_: Dict[str, Transform] = {
        n: Transform(t.p, t.q) for n, t in input_locals.items()
    }
    calls: List[ReferenceCall] = []

    for idx, c in enumerate(active):
        worlds = _forward_kinematics(skeleton, locals_)
        reads = sorted(c.reads())
        read_poses = {b: _round_pose(worlds[b]) for b in reads}

        if isinstance(c, LimitRotation):
            before = c.violation_local(skeleton, worlds[c.owner])
        else:
            before = c.residual(worlds)
        result = c.propose(skeleton, worlds)

        parent_w = _parent_world(skeleton, c.owner, worlds)
        parent_name = skeleton.bones[c.owner].parent
        if parent_name is None:
            locals_[c.owner] = Transform(result.proposed_world.p,
                                         result.proposed_world.q)
        else:
            locals_[c.owner] = parent_w.inverse() * result.proposed_world

        new_worlds = _forward_kinematics(skeleton, locals_)
        if isinstance(c, LimitRotation):
            after = c.violation_local(skeleton, new_worlds[c.owner])
        else:
            tmp = dict(worlds)
            tmp[c.owner] = result.proposed_world
            after = c.residual(tmp)

        calls.append(ReferenceCall(
            order_index=idx, name=c.name, kind=c.kind, owner=c.owner,
            reads=reads, read_poses=read_poses,
            written_pose=_round_pose(result.proposed_world),
            residual_before=round(before, 10),
            residual_after=round(after, 10),
        ))

    final = _forward_kinematics(skeleton, locals_)
    return ReferenceResult(
        cycles=[], edges=edges,
        write_order=[c.name for c in active],
        calls=calls,
        final_worlds={n: _round_pose(t) for n, t in final.items()},
        feasible=True,
        reason="oracle linear pass complete",
    )
