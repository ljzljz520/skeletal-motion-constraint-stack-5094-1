"""Frame timeline and scrub control.

A frame stores per-bone local-space *input* transforms (the animated action
data before constraints). Scrubbing reapplies those inputs, so a reverse scrub
genuinely rebuilds the input world poses instead of reusing the previous
constraint output.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .math3d import Quat, Transform, Vec3


@dataclass
class Frame:
    frame_id: int
    label: str
    locals: Dict[str, Transform] = field(default_factory=dict)

    def to_dict(self):
        return {
            "frame_id": self.frame_id,
            "label": self.label,
            "locals": {
                n: [[t.p.x, t.p.y, t.p.z], [t.q.w, t.q.x, t.q.y, t.q.z]]
                for n, t in sorted(self.locals.items())
            },
        }


class FrameTimeline:
    def __init__(self, skeleton):
        self.skeleton = skeleton
        self.frames: List[Frame] = []
        self.current_id: Optional[int] = None
        self.last_direction = "forward"

    def add_frame(self, frame_id, label, locals_override: Optional[Dict[str, Transform]] = None):
        data = {}
        if locals_override:
            # Defensive copies: frame inputs must never alias the skeleton's
            # live Transform objects, or constraint writes would mutate the
            # stored animation data through a shared reference.
            for name, t in locals_override.items():
                data[name] = Transform(
                    Vec3(t.p.x, t.p.y, t.p.z),
                    Quat(t.q.w, t.q.x, t.q.y, t.q.z),
                )
        frame = Frame(frame_id=frame_id, label=label, locals=data)
        self.frames.append(frame)
        self.frames.sort(key=lambda f: f.frame_id)
        return frame

    def frame_ids(self):
        return [f.frame_id for f in self.frames]

    def get(self, frame_id) -> Frame:
        for f in self.frames:
            if f.frame_id == frame_id:
                return f
        raise KeyError(frame_id)

    def apply_frame(self, frame_id) -> str:
        target = self.get(frame_id)
        if self.current_id is None:
            direction = "forward"
        elif frame_id < self.current_id:
            direction = "reverse"
        elif frame_id > self.current_id:
            direction = "forward"
        else:
            direction = self.last_direction
        self.last_direction = direction
        self.current_id = frame_id

        self.skeleton.reset_to_rest()
        for name, t in target.locals.items():
            self.skeleton.set_local(
                name,
                Transform(Vec3(t.p.x, t.p.y, t.p.z),
                          Quat(t.q.w, t.q.x, t.q.y, t.q.z)),
            )
        return direction

    def scrub(self, frame_id) -> str:
        return self.apply_frame(frame_id)

    def step(self, delta) -> Optional[str]:
        ids = self.frame_ids()
        if self.current_id is None:
            nxt = ids[0]
        else:
            idx = ids.index(self.current_id)
            j = min(max(idx + delta, 0), len(ids) - 1)
            if j == idx:
                return None
            nxt = ids[j]
        return self.apply_frame(nxt)

    # ------------------------------------------------------------- fixtures
    @staticmethod
    def demo_frames(skeleton) -> "FrameTimeline":
        """Four frames; only paper_head local input changes between them.

        The single-input variation is required by the side-by-side check that
        changing one input of the three linked paper joints changes the
        recorded write order/poses without touching the rest of the rig.
        """
        tl = FrameTimeline(skeleton)
        base_head_rest = skeleton.bones["paper_head"].rest_local

        tl.add_frame(1, "静息纸偶", {})
        tl.add_frame(2, "头部左摆", {
            "paper_head": Transform(
                base_head_rest.p,
                Quat.from_euler(0.0, 0.0, 0.5),
            ),
        })
        tl.add_frame(3, "头部前探", {
            "paper_head": Transform(
                base_head_rest.p,
                Quat.from_euler(0.45, 0.0, 0.0),
            ),
        })
        tl.add_frame(4, "头部右回", {
            "paper_head": Transform(
                base_head_rest.p,
                Quat.from_euler(0.0, 0.0, -0.55),
            ),
        })
        return tl
