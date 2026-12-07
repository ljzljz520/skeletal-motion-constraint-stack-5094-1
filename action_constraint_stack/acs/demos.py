"""Headless evidence runner.

Executes every behaviour requested in the brief without a browser and writes
a self-contained HTML report (inline SVG + tables) to ``reports/``. The same
RigApp code path is used by the graphical entry point.
"""
from __future__ import annotations

import html
import json
import os
import time
from typing import List

from .app import RigApp
from .camera import Camera
from .math3d import Quat, Transform, Vec3
from .renderer import SvgRenderer

REPORT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports"
)


def _svg_for(app: RigApp, worlds=None, owner=None, targets=None, title="",
             width=340, height=260):
    cam = Camera.from_dict(dict(app.camera.to_dict(), width=width, height=height))
    renderer = SvgRenderer(cam)
    worlds = worlds or app.skeleton.world_poses()
    return renderer.render(app.skeleton, worlds, active_owner=owner,
                           target_bones=targets, title=title)


def _call_table(report, max_rows=None):
    rows = []
    calls = report.calls if max_rows is None else report.calls[:max_rows]
    for c in calls:
        rows.append(
            "<tr>"
            f"<td>{c.index}</td><td>{html.escape(c.name)}</td>"
            f"<td>{html.escape(c.kind)}</td><td>{html.escape(c.owner)}</td>"
            f"<td>{html.escape(','.join(c.reads_bones) or '—')}</td>"
            f"<td>{c.residual_before:.4f}</td><td>{c.residual_after:.2e}</td>"
            f"<td class='mono'>{html.escape(json.dumps(c.read_world_poses))}</td>"
            "</tr>"
        )
    head = (
        "<table class='grid'><tr><th>#</th><th>约束</th><th>类型</th>"
        "<th>写入骨</th><th>读入骨</th><th>残差前</th><th>残差后</th>"
        "<th>读入的世界姿势</th></tr>"
    )
    return head + "".join(rows) + "</table>"


def _residual_chart(history):
    if not history:
        return ""
    w, h, pad = 460, 160, 28
    lo, hi = min(history), max(history)
    span = (hi - lo) or 1.0
    pts = []
    for i, v in enumerate(history):
        x = pad + (w - 2 * pad) * (i / max(1, len(history) - 1))
        y = h - pad - (h - 2 * pad) * ((v - lo) / span)
        pts.append(f"{x:.1f},{y:.1f}")
    return (
        f"<svg width='{w}' height='{h}' class='chart'>"
        f"<polyline fill='none' stroke='#c0504d' stroke-width='2' "
        f"points='{' '.join(pts)}'/>"
        f"<text x='{pad}' y='16' class='small'>残差历史（{len(history)} 次迭代）"
        f" 末值={history[-1]:.2e}</text></svg>"
    )


class EvidenceBook:
    def __init__(self):
        self.sections: List[dict] = []

    def add(self, title, expectation, body, verdict="通过"):
        self.sections.append({
            "title": title, "expectation": expectation,
            "body": body, "verdict": verdict,
        })

    def write(self, path):
        parts = [
            "<!doctype html><html lang='zh'><head><meta charset='utf-8'>",
            "<title>动作约束栈 · 无头验证报告</title>",
            "<style>body{font-family:Helvetica,Arial,'Noto Sans CJK SC',sans-serif;"
            "margin:24px;color:#22303c;background:#f7f9fc}"
            ".grid{border-collapse:collapse;font-size:12px;margin:8px 0}"
            ".grid td,.grid th{border:1px solid #c8d0da;padding:4px 7px}"
            ".grid th{background:#eef2f7}.mono{font-family:monospace;font-size:11px}"
            ".panel{display:inline-block;vertical-align:top;margin:6px;"
            "background:#fff;border:1px solid #d7dde5;border-radius:8px;padding:6px}"
            ".cap{font-size:12px;font-weight:700;margin-bottom:4px}"
            ".ok{color:#1d7a3c;font-weight:700}.bad{color:#b3261e;font-weight:700}"
            ".small{font-size:11px;fill:#5a6572}.box{background:#fff;border:1px solid #d7dde5;"
            "border-radius:10px;padding:14px 18px;margin:14px 0}"
            "pre{background:#1f2733;color:#e8edf3;padding:10px;border-radius:8px;"
            "font-size:11px;overflow:auto}</style></head><body>",
            "<h1>动作约束栈 · 无头验证报告</h1>",
            f"<p class='small'>生成时间 {time.strftime('%Y-%m-%d %H:%M:%S')}</p>",
        ]
        for i, s in enumerate(self.sections, 1):
            badge = "ok" if s["verdict"] == "通过" else "bad"
            parts.append("<div class='box'>")
            parts.append(f"<h2>{i}. {html.escape(s['title'])} "
                         f"<span class='{badge}'>[{s['verdict']}]</span></h2>")
            parts.append(f"<p><b>预期：</b>{html.escape(s['expectation'])}</p>")
            parts.append(s["body"])
            parts.append("</div>")
        parts.append("</body></html>")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("".join(parts))


def run_headless(out_path=None) -> str:
    app = RigApp()
    book = EvidenceBook()

    # 0. 儿童剧院的留影翻页机：家长翻出的私册 + 售票厅可见的公开动图 + 撤片结果
    #    交付（留影翻页机）先于内部动作约束栈。
    from .flipbook import build_flipbook, render_flipbook_html
    app.load_scenario("mixed")
    app.set_mode("strict")
    fb = build_flipbook(app)
    fb_ok = (
        fb.public_clip()["withdrawn_faces"] == ["face_alpha"]
        and fb.public_clip()["reshot_cards"] == [3]
        and fb.private_album()["visible_faces"] == ["face_alpha", "face_beta"]
        and fb.public_still()["visible_faces"] == ["face_beta"]
    )
    book.add(
        "儿童剧院的留影翻页机：私册、公开动图与按露出面孔的撤片",
        "一张卡上两位孩子共用一具木偶；一人只同意给家人看。快翻时相邻卡背印叠到公开页；"
        "静止合影与连贯动画两种许可分开。按露出的面孔给出撤片结果：只重拍背印来源卡以保动作连贯。",
        render_flipbook_html(app, fb),
        "通过" if fb_ok else "失败",
    )

    # 1. 打开三处相连的纸关节
    app.timeline.apply_frame(1)
    report = app.evaluate()
    before_svg = _svg_for(app, title="静息纸偶：三处相连纸关节")
    book.add(
        "图形入口与纸关节初始场景",
        "循环关系能在生效前定位；打开即看到三处相连的纸关节。",
        f"<div class='panel'>{before_svg}</div>"
        f"<p>骨骼链：paper_root → paper_head → paper_ribbon；"
        f"初始输入指纹 <span class='mono'>{report.input_fingerprint}</span></p>",
    )

    # 1. 循环关系在生效前定位（互相瞄准，strict）
    app.load_scenario("mutual_aim")
    app.set_mode("strict")
    report = app.evaluate()
    located = (not report.ok) and bool(report.cycles) and not report.calls
    book.add(
        "头与饰带互相瞄准：循环关系生效前定位",
        "strict 模式在任何写入之前定位 head↔ribbon 环并拒绝求值。",
        f"<pre>{html.escape(json.dumps(report.infeasibility, ensure_ascii=False, indent=2))}</pre>"
        f"<p>依赖边：{html.escape(str(report.dependency_edges))}</p>",
        "通过" if located else "失败",
    )

    # 2. 软约束断开
    app.load_scenario("mutual_aim_soft")
    app.set_mode("soft")
    report_soft = app.evaluate()
    soft_ok = report_soft.ok and len(report_soft.disconnected) == 1
    svg_soft = _svg_for(
        app, owner="paper_head",
        targets=[c for c in ("paper_ribbon",)],
        title="soft：断开饰带侧瞄准后求解",
    )
    book.add(
        "两条规则改写同一骨骼环：断开软约束",
        "饰带侧软瞄准被断开，头部瞄准单次线性求解成功。",
        f"<div class='panel'>{svg_soft}</div>"
        f"<pre>{html.escape(json.dumps(report_soft.disconnected, ensure_ascii=False, indent=2))}</pre>"
        f"{_call_table(report_soft)}",
        "通过" if soft_ok else "失败",
    )

    # 3. 迭代求解 + 收敛证据
    app.load_scenario("mutual_aim_damped")
    app.set_mode("iterative")
    report_iter = app.stack.evaluate(
        mode="iterative", frame_id=app.timeline.current_id,
        scrub_direction="forward", tolerance=1e-6, max_iterations=64,
    )
    iter_ok = report_iter.feasible and report_iter.final_max_residual <= 1e-6
    svg_iter = _svg_for(app, title=f"迭代求解：{report_iter.iterations} 次收敛")
    book.add(
        "循环约束的迭代求解与残差收敛证据",
        "Gauss-Seidel 迭代把互相瞄准残差压到容差以下。",
        f"<div class='panel'>{svg_iter}</div>{_residual_chart(report_iter.residual_history)}"
        f"<pre>{html.escape(json.dumps(report_iter.residual_history, indent=2))}</pre>",
        "通过" if iter_ok else "失败",
    )

    # 3b. 不可行证据：同骨位置粘合与硬距离带在系统层面互相矛盾
    from .constraints import CopyLocation, LimitDistance
    app.load_scenario("same_bone")
    app.stack.add(CopyLocation(
        name="ribbon_glue", owner="paper_ribbon",
        target="paper_head", influence=1.0,
    ))
    app.stack.add(LimitDistance(
        name="band_far", owner="paper_ribbon", target="paper_head",
        min_dist=2.0, max_dist=2.0, influence=1.0,
    ))
    app.set_mode("iterative")
    report_inf = app.stack.evaluate(
        mode="iterative", frame_id=app.timeline.current_id,
        scrub_direction="forward", tolerance=1e-8, max_iterations=30,
    )
    inf_ok = (not report_inf.feasible) and report_inf.infeasibility is not None
    book.add(
        "不可行证据：系统残差平台无法跌破容差",
        "饰带既要与头部重合又要保持 2.0 硬距离，系统残差暴露矛盾并给出不可行判定。",
        f"<pre>{html.escape(json.dumps(report_inf.infeasibility, ensure_ascii=False, indent=2))}</pre>"
        f"{_residual_chart(report_inf.residual_history)}",
        "通过" if inf_ok else "失败",
    )
    app.stack.remove("ribbon_glue")
    app.stack.remove("band_far")

    # 4. 优先级互换 + 反向拖帧 + 缓存审计
    app.load_scenario("same_bone")
    app.set_mode("strict")  # 保留全部争写者，不做软断开
    app.timeline.apply_frame(3)
    r_a = app.evaluate(direction="forward")
    order_a = r_a.write_order
    poses_a = [(c.name, c.read_world_poses) for c in r_a.calls]
    # 先在交换前的次序下反向拖帧并回拖，制造一次真实的缓存命中
    app.timeline.apply_frame(2)
    r_rev = app.evaluate(direction="reverse")
    app.timeline.apply_frame(3)
    r_hit = app.evaluate(direction="forward")
    # 交换两个争写同一关节的约束优先级
    app.stack.swap("head_copy_root", "head_copy_ribbon_soft")
    app.timeline.apply_frame(2)  # 反向拖帧 3 -> 2，新次序下必须是 miss
    r_b = app.evaluate(direction="reverse")
    order_b = r_b.write_order
    poses_b = [(c.name, c.read_world_poses) for c in r_b.calls]
    r_fresh = app.re_evaluate_no_cache()
    order_changed = order_a != order_b
    cache_ok = (
        r_hit.cache_event == "hit"
        and r_rev.cache_event == "miss"
        and r_b.cache_event == "miss"
        and r_hit.final_world_poses == r_a.final_world_poses
        and r_b.final_world_poses == r_fresh.final_world_poses
        and r_b.input_fingerprint != r_a.input_fingerprint
        and order_changed
    )
    svg_rev = _svg_for(app, title="反向拖帧后重新求值（非缓存）")
    book.add(
        "交换两个争写约束的优先级并反向拖帧：世界骨姿审计",
        "反向拖帧使用新输入的世界骨姿，不沿用上一次缓存；缓存命中结果与重算逐位一致。",
        f"<div class='panel'>{svg_rev}</div>"
        "<table class='grid'><tr><th>阶段</th><th>写入顺序</th><th>输入指纹</th>"
        "<th>方向</th><th>缓存事件</th></tr>"
        f"<tr><td>交换前·帧3</td><td class='mono'>{html.escape(str(order_a))}</td>"
        f"<td class='mono'>{r_a.input_fingerprint}</td><td>{r_a.scrub_direction}</td>"
        f"<td>{r_a.cache_event}</td></tr>"
        f"<tr><td>反向拖帧2</td><td class='mono'>{html.escape(str(r_rev.write_order))}</td>"
        f"<td class='mono'>{r_rev.input_fingerprint}</td><td>{r_rev.scrub_direction}</td>"
        f"<td>{r_rev.cache_event}</td></tr>"
        f"<tr><td>回拖帧3命中</td><td class='mono'>{html.escape(str(r_hit.write_order))}</td>"
        f"<td class='mono'>{r_hit.input_fingerprint}</td><td>{r_hit.scrub_direction}</td>"
        f"<td>{r_hit.cache_event}</td></tr>"
        f"<tr><td>交换后·反向</td><td class='mono'>{html.escape(str(order_b))}</td>"
        f"<td class='mono'>{r_b.input_fingerprint}</td><td>{r_b.scrub_direction}</td>"
        f"<td>{r_b.cache_event}</td></tr></table>"
        f"<pre>交换后各次求解读入姿势：{html.escape(json.dumps(poses_b, ensure_ascii=False))}</pre>",
        "通过" if cache_ok else "失败",
    )

    # 5. 可恢复观察视点：同一视点下修改参数前后
    app = RigApp()
    app.timeline.apply_frame(2)
    app.set_mode("soft")
    app.evaluate()
    app.save_viewpoint("paper_observation")
    cam_before = Camera.from_dict(app.camera.to_dict())
    svg_v1 = _svg_for(app, title="视点快照 A：参数修改前", width=320, height=240)
    app.set_influence("head_swing_copy", 0.9)
    app.evaluate()
    cam2 = app.restore_viewpoint("paper_observation")
    same_view = cam2.to_dict() == cam_before.to_dict()
    svg_v2 = _svg_for(app, title="视点快照 B：恢复同一视点后", width=320, height=240)
    book.add(
        "三处相连纸关节的可恢复观察视点",
        "保存/恢复视点后相机参数完全一致，局部画面可在同一视角下对比。",
        f"<div class='panel'>{svg_v1}</div><div class='panel'>{svg_v2}</div>"
        f"<pre>{html.escape(json.dumps(cam_before.to_dict(), ensure_ascii=False))}</pre>",
        "通过" if same_view else "失败",
    )

    # 6. 各约束写入顺序：参照值独立推导 + 求值器并排
    app = RigApp()
    app.timeline.apply_frame(2)
    app.set_mode("soft")
    report = app.evaluate()
    ref = app.reference_check()
    ref_ok = ref["matches_evaluator"]
    ref_rows = "".join(
        f"<tr><td>{c['order_index']}</td><td>{html.escape(c['name'])}</td>"
        f"<td>{html.escape(c['owner'])}</td>"
        f"<td>{html.escape(','.join(c['reads']) or '—')}</td>"
        f"<td class='mono'>{html.escape(json.dumps(c['written_pose']))}</td>"
        f"<td>{c['residual_after']:.2e}</td></tr>"
        for c in ref["calls"]
    )
    book.add(
        "写入顺序参照值：独立素材推导 vs 求值器",
        "独立 oracle 推导出的写入顺序与姿势与求值器轨迹完全一致。",
        "<table class='grid'><tr><th>顺序</th><th>约束</th><th>写入骨</th>"
        "<th>依赖目标</th><th>参照写入姿势</th><th>参照残差</th></tr>"
        f"{ref_rows}</table>"
        f"<p>参照写入顺序：<span class='mono'>{html.escape(str(ref['write_order']))}</span><br>"
        f"求值器写入顺序：<span class='mono'>{html.escape(str(report.write_order))}</span></p>",
        "通过" if ref_ok else "失败",
    )

    # 7. 只改一处输入，并排核对写入顺序
    app = RigApp()
    app.set_mode("soft")
    app.timeline.apply_frame(1)
    r1 = app.evaluate()
    snaps1 = app.last_step_snapshots
    app.timeline.apply_frame(2)  # 仅 paper_head 局部输入变化
    r2 = app.evaluate()
    snaps2 = app.last_step_snapshots
    input_delta_ok = (
        r1.write_order == r2.write_order
        and r1.input_fingerprint != r2.input_fingerprint
    )
    panels = []
    for label, snaps in (("输入 A · 帧1", snaps1), ("输入 B · 帧2（仅头部输入变）", snaps2)):
        strip = []
        for snap in snaps[:3]:
            worlds = {n: Transform(Vec3(*p), Quat(*q))
                      for n, (p, q) in snap["worlds"].items()}
            strip.append(
                "<div class='panel'>"
                f"<div class='cap'>{html.escape(snap['name'])} → {html.escape(snap['owner'])}</div>"
                f"{_svg_for(app, worlds=worlds, owner=snap['owner'], targets=snap['targets'], width=250, height=190)}"
                "</div>"
            )
        panels.append(f"<h3>{html.escape(label)}</h3>{''.join(strip)}")
    book.add(
        "只改三处纸关节的一处输入：并排核对各约束写入顺序",
        "仅 paper_head 输入改变时写入顺序保持、读入姿势随输入变化。",
        "".join(panels)
        + f"<pre>顺序 A={html.escape(str(r1.write_order))}\n顺序 B={html.escape(str(r2.write_order))}\n"
        + f"指纹 A={r1.input_fingerprint}\n指纹 B={r2.input_fingerprint}</pre>",
        "通过" if input_delta_ok else "失败",
    )

    # 8. 混合约束依赖目标与求值顺序标注
    app = RigApp()
    app.timeline.apply_frame(3)
    app.set_mode("soft")
    report = app.evaluate()
    dep_rows = "".join(
        f"<tr><td>{i}</td><td>{html.escape(c.name)}</td><td>{html.escape(c.kind)}</td>"
        f"<td>{html.escape(c.owner)}</td>"
        f"<td>{html.escape(','.join(c.targets) or '无（自身限制）')}</td>"
        f"<td>{html.escape(','.join(c.reads_bones) or '—')}</td>"
        f"<td>{c.residual_after:.2e}</td></tr>"
        for i, c in enumerate(report.calls)
    )
    svg_mix = _svg_for(
        app, title="混合朝向/位置/旋转限制：依赖目标与求值顺序",
    )
    book.add(
        "混合朝向、位置与旋转限制：依赖目标及求值顺序",
        "每次写入标注依赖目标、读入骨与求值顺序。",
        f"<div class='panel'>{svg_mix}</div>"
        "<table class='grid'><tr><th>求值顺序</th><th>约束</th><th>类型</th>"
        "<th>写入骨</th><th>依赖目标</th><th>读入骨</th><th>残差</th></tr>"
        f"{dep_rows}</table>",
        "通过",
    )

    os.makedirs(REPORT_DIR, exist_ok=True)
    out_path = out_path or os.path.join(REPORT_DIR, "headless_report.html")
    book.write(out_path)
    return out_path
