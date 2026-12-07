"""Deterministic SVG renderer for the paper-joint rig and constraint graph.

The renderer only consumes world poses handed to it (never the skeleton's
current state), so snapshots taken at each evaluation step show exactly what
the constraint stack wrote.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

from .camera import Camera
from .math3d import Quat, Transform, Vec3

BONE_COLORS = {
    "paper_root": "#7d5a3c",
    "paper_head": "#c0504d",
    "paper_ribbon": "#4f81bd",
}
HIGHLIGHT = "#ffb000"
TARGET_COLOR = "#2e9e5b"
GRID_COLOR = "#d9dde3"
TEXT_COLOR = "#2b3038"


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


class SvgRenderer:
    def __init__(self, camera: Camera):
        self.camera = camera

    def _p(self, p: Vec3):
        x, y, z = self.camera.project(p)
        if math.isnan(x):
            return None
        return x, y

    def render(self, skeleton, worlds: Dict[str, Transform],
               active_owner: Optional[str] = None,
               target_bones: Optional[List[str]] = None,
               constraint_edges: Optional[List[List[str]]] = None,
               title: str = "") -> str:
        target_bones = set(target_bones or [])
        w, h = self.camera.width, self.camera.height
        parts: List[str] = []
        parts.append(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">'
        )
        parts.append(f'<rect width="{w}" height="{h}" fill="#f6f8fb"/>')
        parts.append(self._grid())

        # constraint dependency edges (dashed, behind bones)
        if constraint_edges:
            positions = {n: worlds[n].p for n in worlds}
            for edge in constraint_edges:
                a, b = edge
                pa, pb = self._p(positions[a]), self._p(positions[b])
                if pa and pb:
                    parts.append(
                        f'<line x1="{pa[0]:.1f}" y1="{pa[1]:.1f}" '
                        f'x2="{pb[0]:.1f}" y2="{pb[1]:.1f}" '
                        f'stroke="#8e44ad" stroke-width="1.4" '
                        f'stroke-dasharray="6 5" opacity="0.75"/>'
                    )

        # depth-sorted bones
        draw_items = []
        for name in skeleton.order:
            head, tail = skeleton.head_tail(name, worlds)
            z = self.camera.project((head + tail) * 0.5)[2]
            draw_items.append((z, name, head, tail))
        draw_items.sort(key=lambda it: -it[0])

        for _, name, head, tail in draw_items:
            pa, pb = self._p(head), self._p(tail)
            if not pa or not pb:
                continue
            color = BONE_COLORS.get(name, "#555")
            width = 11 if name == active_owner else 7
            stroke = HIGHLIGHT if name == active_owner else color
            parts.append(
                f'<line x1="{pa[0]:.1f}" y1="{pa[1]:.1f}" '
                f'x2="{pb[0]:.1f}" y2="{pb[1]:.1f}" '
                f'stroke="{stroke}" stroke-width="{width}" '
                f'stroke-linecap="round" opacity="0.95"/>'
            )
            # joint hinge marker
            r = 6.5 if name != active_owner else 9
            fill = HIGHLIGHT if name == active_owner else "#ffffff"
            parts.append(
                f'<circle cx="{pa[0]:.1f}" cy="{pa[1]:.1f}" r="{r}" '
                f'fill="{fill}" stroke="{color}" stroke-width="2.5"/>'
            )
            label = skeleton.bones[name].meta.get("label", name)
            parts.append(
                f'<text x="{pa[0] + 10:.1f}" y="{pa[1] - 8:.1f}" '
                f'font-size="12" fill="{TEXT_color_or_highlight(name, target_bones)}">'
                f'{_esc(label)}</text>'
            )
            if name in target_bones:
                parts.append(
                    f'<circle cx="{pb[0]:.1f}" cy="{pb[1]:.1f}" r="5" '
                    f'fill="{TARGET_COLOR}"/>'
                )

        if title:
            parts.append(
                f'<text x="14" y="24" font-size="15" font-weight="700" '
                f'fill="{TEXT_COLOR}">{_esc(title)}</text>'
            )
        cam = self.camera
        parts.append(
            f'<text x="14" y="{h - 12}" font-size="11" fill="#6a7280">'
            f'az={math.degrees(cam.azimuth):.0f}° '
            f'el={math.degrees(cam.elevation):.0f}° d={cam.distance:.1f}</text>'
        )
        parts.append("</svg>")
        return "".join(parts)

    def _grid(self):
        out = ['<g opacity="0.8">']
        cam = self.camera
        for i in range(-4, 5):
            a = self._p(Vec3(float(i), 0.0, -4.0))
            b = self._p(Vec3(float(i), 0.0, 4.0))
            c = self._p(Vec3(-4.0, 0.0, float(i)))
            d = self._p(Vec3(4.0, 0.0, float(i)))
            for p0, p1 in ((a, b), (c, d)):
                if p0 and p1:
                    out.append(
                        f'<line x1="{p0[0]:.1f}" y1="{p0[1]:.1f}" '
                        f'x2="{p1[0]:.1f}" y2="{p1[1]:.1f}" '
                        f'stroke="{GRID_COLOR}" stroke-width="1"/>'
                    )
        origin = self._p(Vec3())
        if origin:
            out.append(
                f'<circle cx="{origin[0]:.1f}" cy="{origin[1]:.1f}" r="3" '
                f'fill="#9aa3af"/>'
            )
        out.append("</g>")
        return "".join(out)


def TEXT_color_or_highlight(name, target_bones):
    return TARGET_COLOR if name in target_bones else TEXT_COLOR


def render_step_strip(skeleton, snapshots: List[dict], camera: Camera) -> str:
    """Small side-by-side SVG strip: one panel per constraint write step."""
    panels = []
    base_cam = camera.to_dict()
    for idx, snap in enumerate(snapshots):
        cam = Camera.from_dict(dict(base_cam, width=300, height=240))
        renderer = SvgRenderer(cam)
        worlds = {
            n: Transform(Vec3(*p), Quat(*q))
            for n, (p, q) in snap["worlds"].items()
        }
        svg = renderer.render(
            skeleton, worlds,
            active_owner=snap.get("owner"),
            target_bones=snap.get("targets", []),
            title=f"{idx + 1}. {snap['name']}",
        )
        panels.append(
            f'<div class="panel"><div class="cap">{_esc(snap["name"])} '
            f'写入 {_esc(snap["owner"])}</div>{svg}</div>'
        )
    return "".join(panels)
