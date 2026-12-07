/* Browser client for the paper-joint action constraint stack.
 * Talks to the stdlib-only server over a hand-rolled WebSocket. */
"use strict";

const $ = (id) => document.getElementById(id);
let ws = null;
let STATE = null;
let FLIPBOOK = null;        // record from the server (private album + public clip)
let FLIPPLAY = [];          // card ids the viewer is flipping
let FLIPINDEX = 0;
let FLIPMODE = "album";     // "album" (私册) | "public" (公开动图)
let flipTimer = null;
let interactionMode = "orbit";

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => {
    $("conn-dot").className = "dot on";
    $("conn-text").textContent = "已连接";
  };
  ws.onclose = () => {
    $("conn-dot").className = "dot off";
    $("conn-text").textContent = "连接断开，重连中…";
    setTimeout(connect, 1200);
  };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "state") {
      STATE = msg.state;
      render();
      requestFlipbook();
    } else if (msg.type === "flipbook") {
      FLIPBOOK = msg.data;
      renderFlipbook();
    } else if (msg.type === "reference") {
      STATE = msg.state;
      render();
      showReference(msg.data);
    } else if (msg.type === "error") {
      alert(msg.message);
    }
  };
}

function send(action) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(action));
  }
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---------------------------------------------------------------- rendering
function render() {
  if (!STATE) return;
  renderControls();
  renderSvg();
  renderConstraints();
  renderDeps();
  renderTrace();
  renderResidual();
  renderSnapshots();
  renderBanner();
}

// ------------------------------------------------------------- flipbook viewer
function requestFlipbook() {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({ type: "flipbook_record" }));
}

function cardById(id) {
  if (!FLIPBOOK || !FLIPBOOK.faces_by_card) return null;
  return FLIPBOOK.faces_by_card[String(id)] || null;
}

function setFlipMode(mode) {
  FLIPMODE = mode;
  $("play-album").classList.toggle("on", mode === "album");
  $("play-public").classList.toggle("on", mode === "public");
  const data = FLIPBOOK || {};
  if (mode === "album") {
    FLIPPLAY = (data.private_album && data.private_album.cards) || [];
  } else {
    FLIPPLAY = (data.public_clip && data.public_clip.frames) || [];
  }
  FLIPINDEX = 0;
  renderFlipViewer();
}

function currentFlipCardId() {
  if (!FLIPPLAY.length) return null;
  return FLIPPLAY[Math.min(FLIPINDEX, FLIPPLAY.length - 1)];
}

function publicErasedFaces() {
  const data = FLIPBOOK || {};
  const st = (data.public_still && data.public_still.withdrawn_faces) || [];
  const cl = (data.public_clip && data.public_clip.withdrawn_faces) || [];
  return new Set([...st, ...cl]);
}

function privateErasedFaces() {
  const data = FLIPBOOK || {};
  return new Set((data.private_album && data.private_album.withdrawn_faces) || []);
}

function renderFlipbook() {
  if (!FLIPBOOK) return;
  // Choose the default viewer per mode the first time data arrives.
  if (!FLIPPLAY.length) setFlipMode(FLIPMODE);
  renderFlipInfo();
  renderFlipVerdicts();
  renderFlipViewer();
}

function renderFlipInfo() {
  const d = FLIPBOOK;
  const rows = [];
  const still = d.public_still || {};
  const clip = d.public_clip || {};
  const album = d.private_album || {};
  rows.push(rowHtml("私册（家长翻动）", album.flip, (album.cards || []).join(","),
    (album.visible_faces || []).join(", "),
    (album.withdrawn_faces || []).join(", ") || "—"));
  rows.push(rowHtml("公开合影（售票厅）", still.flip, (still.cards || []).join(","),
    (still.visible_faces || []).join(", "),
    (still.withdrawn_faces || []).join(", ") || "—"));
  rows.push(rowHtml("公开动图（售票厅）", clip.flip, (clip.gif_frames || []).join(","),
    (clip.visible_faces || []).join(", "),
    (clip.withdrawn_faces || []).join(", ") || "—"));
  $("flipbook-info").innerHTML = `
    <table class="grid">
      <tr><th>产品</th><th>翻法</th><th>纸卡</th><th>可见面孔</th><th>撤下</th></tr>
      ${rows.join("")}
    </table>
    <p class="cmeta">家庭许可两张（静止合影 / 连贯动画）在签收前交到影社。</p>`;
}

function rowHtml(name, flip, cards, faces, withdrawn) {
  return `<tr><td>${esc(name)}</td><td>${esc(flip || "—")}</td>
    <td class="mono">${esc(cards || "—")}</td>
    <td>${esc(faces || "—")}</td><td>${esc(withdrawn)}</td></tr>`;
}

function renderFlipVerdicts() {
  const list = (FLIPBOOK.takedowns || []);
  if (!list.length) { $("flipbook-verdicts").innerHTML = ""; return; }
  const rows = list.map((t) => `
    <tr>
      <td>${esc(t.product)}</td>
      <td>${esc(t.face)}</td>
      <td>${t.permitted ? "通过" : "撤片"}</td>
      <td class="mono">${esc(JSON.stringify(t.exposed_cards))}</td>
      <td class="mono">${esc(t.action)}</td>
      <td class="mono">${esc(JSON.stringify(t.touched_cards))}</td>
      <td>${esc(t.note)}</td>
    </tr>`).join("");
  $("flipbook-verdicts").innerHTML = `
    <h2>按露出的面孔给出的撤片结果</h2>
    <table class="grid">
      <tr><th>产品</th><th>面孔</th><th>结论</th><th>露出纸卡</th>
          <th>撤片方式</th><th>触及纸卡</th><th>说明</th></tr>
      ${rows}
    </table>`;
}

function renderFlipViewer() {
  const id = currentFlipCardId();
  if (id == null) {
    $("flip-svg").innerHTML = "";
    $("flip-caption").textContent = "无纸卡";
    return;
  }
  const stage = (FLIPBOOK.cards_svg || {})[String(id)] || null;
  const card = cardById(id) || { front: [], back: [] };
  const erased = FLIPMODE === "album" ? privateErasedFaces()
                                      : publicErasedFaces();
  const front = (card.front || []).filter((f) => !erased.has(f));
  const back = card.back || [];
  $("flip-caption").textContent =
    `纸卡 ${id} · ${FLIPMODE === "album" ? "私册成品（家长翻动）" : "公开动图（售票厅）"}`;
  const svg = stage ? (FLIPMODE === "album" ? stage.svg_album : stage.svg_public)
                    : (STATE && STATE.svg ? STATE.svg : "");
  $("flip-svg").innerHTML = svg;
  $("flip-meta").innerHTML =
    `正面面孔: ${esc(front.join(", ") || "—")} · 背印面孔: ${esc(back.join(", ") || "—")}` +
    (erased.size ? ` · 已抹去: ${esc([...erased].join(", "))}` : "");
  $("flip-pos").textContent = `${FLIPINDEX + 1} / ${FLIPPLAY.length}`;
}

function flipStep(delta) {
  if (!FLIPPLAY.length) return;
  FLIPINDEX = (FLIPINDEX + delta + FLIPPLAY.length) % FLIPPLAY.length;
  renderFlipViewer();
}

function flipPlayToggle() {
  if (flipTimer) {
    clearInterval(flipTimer);
    flipTimer = null;
    $("flip-play").textContent = "▶ 连续翻动";
    $("flip-play").classList.remove("on");
    return;
  }
  $("flip-play").textContent = "⏸ 停止";
  $("flip-play").classList.add("on");
  flipTimer = setInterval(() => flipStep(1), 650);
}

function renderControls() {
  const sel = $("scenario");
  if (!sel.options.length) {
    STATE.scenario_modes.forEach((m) => {
      const o = document.createElement("option");
      o.value = m;
      o.textContent = ({
        mixed: "混合约束（含同骨争写）",
        mutual_aim: "互相瞄准（硬环）",
        mutual_aim_soft: "互相瞄准（含软约束）",
        same_bone: "同关节争写",
      })[m] || m;
      sel.appendChild(o);
    });
  }
  $("mode").value = STATE.mode;
  $("frame").value = STATE.frame_id ?? 1;
  $("frame-label").textContent = STATE.frame_id ?? 1;
  const vs = $("view-select");
  vs.innerHTML = "";
  STATE.viewpoints.forEach((v) => {
    const o = document.createElement("option");
    o.value = v;
    o.textContent = v;
    vs.appendChild(o);
  });
}

function renderSvg() {
  if (STATE.svg) {
    $("svg-host").innerHTML = STATE.svg;
  }
}

function renderBanner() {
  const r = STATE.report;
  const b = $("banner");
  if (!r) { b.classList.add("hidden"); return; }
  b.classList.remove("hidden");
  if (!r.ok) {
    b.classList.remove("good");
    const cyc = (r.infeasibility && r.infeasibility.cycles) || [];
    b.innerHTML = `<b>循环关系已在生效前定位：</b> ${esc(JSON.stringify(cyc))}<br>` +
      esc(r.message) + (r.infeasibility ? `<br>${esc(r.infeasibility.reason || "")}` : "");
    return;
  }
  b.classList.add("good");
  const disc = r.disconnected.length
    ? `；已断开软约束：${r.disconnected.map((d) => esc(d.constraint)).join(", ")}` : "";
  b.innerHTML = `${esc(r.message)} 写入顺序：<span class="mono">${esc(r.write_order.join(" → "))}</span>${disc}`;
}

function renderConstraints() {
  const ol = $("constraint-list");
  ol.innerHTML = "";
  STATE.constraints.forEach((c, i) => {
    const li = document.createElement("li");
    if (c.soft) li.classList.add("soft");
    if (c.disconnected) li.classList.add("disconnected");
    li.innerHTML = `
      <div class="crow">
        <span class="cname">${esc(c.name)}</span>
        <span class="ckind">${esc(c.kind)}</span>
        <span class="ckind">写: ${esc(c.owner)}</span>
        ${c.soft ? '<span class="ckind">soft</span>' : ""}
        <span class="cbtns">
          <button data-act="up" ${i === 0 ? "disabled" : ""}>↑</button>
          <button data-act="down" ${i === STATE.constraints.length - 1 ? "disabled" : ""}>↓</button>
          <button data-act="toggle">${c.enabled ? "停用" : "启用"}</button>
        </span>
      </div>
      <div class="cmeta">依赖目标: ${esc(c.targets.join(", ") || "无（自身限制）")}
        · 读入骨: ${esc(c.reads.join(", ") || "—")}<br>
        ${esc(c.params)}</div>
      <div class="crow" style="margin-top:5px">
        <span class="cmeta">influence</span>
        <input class="inf" type="range" min="0" max="1" step="0.01" value="${c.influence}">
        <span class="mono">${c.influence.toFixed(2)}</span>
      </div>`;
    li.querySelector(".cbtns").addEventListener("click", (e) => {
      const act = e.target.dataset.act;
      if (act === "up") send({ type: "move", name: c.name, index: i - 1 });
      if (act === "down") send({ type: "move", name: c.name, index: i + 1 });
      if (act === "toggle") send({ type: "enabled", name: c.name, enabled: !c.enabled });
    });
    li.querySelector(".inf").addEventListener("input", (e) => {
      send({ type: "influence", name: c.name, value: parseFloat(e.target.value) });
    });
    ol.appendChild(li);
  });
}

function renderDeps() {
  const host = $("deps");
  const edges = STATE.dependency_edges.map((e) =>
    `<span class="chip">${esc(e[0])} → ${esc(e[1])}</span>`).join("");
  const cycles = STATE.cycles.length
    ? STATE.cycles.map((c) =>
        `<span class="chip cycle">环: ${esc(c.join(" → "))}</span>`).join("")
    : '<span class="chip ok">无环</span>';
  const contend = Object.entries(STATE.same_bone_writers).map(([b, names]) =>
    `<span class="chip cycle">争写 ${esc(b)}: ${esc(names.join(" / "))}</span>`).join("");
  host.innerHTML = `<div>${edges || '<span class="chip">无数据依赖边</span>'}</div>
    <div style="margin-top:6px">${cycles}</div>
    <div style="margin-top:6px">${contend || ""}</div>
    <p class="cmeta">输入世界姿势指纹：<span class="mono">${esc(STATE.input_fingerprint)}</span></p>`;
}

function renderTrace() {
  const r = STATE.report;
  const host = $("trace");
  if (!r || !r.calls.length) {
    host.innerHTML = '<p class="cmeta">本次无写入（环被拦截或无启用约束）。</p>';
    return;
  }
  const rows = r.calls.map((c) => `
    <tr>
      <td>${c.index}</td><td>${esc(c.name)}</td><td>${esc(c.kind)}</td>
      <td>${esc(c.owner)}</td><td>${esc(c.reads_bones.join(",") || "—")}</td>
      <td>${c.residual_before.toFixed(4)}</td>
      <td>${c.residual_after.toExponential(2)}</td>
      <td class="mono" title='${esc(JSON.stringify(c.read_world_poses))}'>
        ${esc(Object.keys(c.read_world_poses).join(","))}</td>
    </tr>`).join("");
  host.innerHTML = `<table class="grid">
    <tr><th>#</th><th>约束</th><th>类型</th><th>写入骨</th><th>读入骨</th>
    <th>残差前</th><th>残差后</th><th>读入姿势键</th></tr>${rows}</table>`;
}

function renderResidual() {
  const r = STATE.report;
  const host = $("residual");
  if (!r) { host.innerHTML = ""; return; }
  const hist = r.residual_history || [];
  let chart = "";
  if (hist.length > 1) {
    const w = 330, h = 120, pad = 24;
    const lo = Math.min(...hist), hi = Math.max(...hist), span = hi - lo || 1;
    const pts = hist.map((v, i) => {
      const x = pad + (w - 2 * pad) * (i / (hist.length - 1));
      const y = h - pad - (h - 2 * pad) * ((v - lo) / span);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(" ");
    chart = `<svg width="${w}" height="${h}">
      <polyline fill="none" stroke="#c0504d" stroke-width="2" points="${pts}"/></svg>`;
  }
  const audit = STATE.cache_audit.slice(-6).map((a) =>
    `<span class="pill ${a.event}">${a.event} · 帧${a.frame_id ?? "-"} · ${esc(a.direction)} · ${esc(a.fingerprint.slice(0, 8))}</span>`
  ).join(" ");
  host.innerHTML = `
    <p class="cmeta">模式: ${esc(r.mode)} · 迭代: ${r.iterations} ·
       最终最大残差: <span class="mono">${r.final_max_residual.toExponential(3)}</span> ·
       可行性: <b>${r.feasible ? "可行" : "不可行"}</b><br>
       拖帧方向: ${esc(r.scrub_direction)} · 缓存事件:
       <span class="pill ${r.cache_event}">${r.cache_event}</span></p>
    ${chart}
    <p class="cmeta">近期缓存审计：</p><div>${audit || "—"}</div>`;
}

function renderSnapshots() {
  const host = $("snaps");
  const snaps = STATE.step_snapshots || [];
  if (!snaps.length) { host.innerHTML = '<p class="cmeta">无中间画面。</p>'; return; }
  // Reuse the authoritative main SVG scene by asking mini panels is expensive;
  // instead show pose data per write plus a compact text diagram.
  host.innerHTML = snaps.slice(0, 8).map((s) => `
    <div class="snap">
      <div class="cap">${esc(s.name)} → ${esc(s.owner)}${s.iteration > 1 ? ` (迭代${s.iteration})` : ""}</div>
      <table class="grid">
        <tr><th>骨</th><th>世界位置 (x,y,z)</th></tr>
        ${Object.entries(s.worlds).map(([b, [p]]) =>
          `<tr><td>${esc(b)}</td><td class="mono">${p.map((v) => v.toFixed(3)).join(", ")}</td></tr>`).join("")}
      </table>
      <div class="cmeta">写入后残差 ${s.residual_after.toExponential(2)}</div>
    </div>`).join("");
}

function showReference(ref) {
  $("modal-title").textContent = "独立参照值核对（oracle 独立推导）";
  const rows = ref.calls.map((c) => `
    <tr><td>${c.order_index}</td><td>${esc(c.name)}</td><td>${esc(c.owner)}</td>
    <td>${esc(c.reads.join(","))}</td>
    <td class="mono">${esc(JSON.stringify(c.written_pose))}</td>
    <td>${c.residual_after.toExponential(2)}</td></tr>`).join("");
  $("modal-body").innerHTML = `
    <p>参照可行性: <b>${ref.feasible ? "可行" : "不可行（环）"}</b> ·
       与求值器一致: <b style="color:${ref.matches_evaluator ? "#1d6b38" : "#b3261e"}">
       ${ref.matches_evaluator ? "是" : "否"}</b></p>
    <p>参照环: <span class="mono">${esc(JSON.stringify(ref.cycles))}</span></p>
    <p>参照写入顺序: <span class="mono">${esc(ref.write_order.join(" → "))}</span></p>
    <table class="grid"><tr><th>顺序</th><th>约束</th><th>写入骨</th><th>读入</th>
      <th>参照写入姿势</th><th>残差</th></tr>${rows}</table>
    ${ref.mismatch ? `<pre class="json">${esc(JSON.stringify(ref.mismatch, null, 2))}</pre>` : ""}`;
  $("modal").classList.remove("hidden");
}

// ---------------------------------------------------------------- controls
$("scenario").addEventListener("change", (e) => send({ type: "scenario", name: e.target.value }));
$("mode").addEventListener("change", (e) => send({ type: "mode", mode: e.target.value }));
$("frame").addEventListener("input", (e) => send({ type: "scrub", frame: parseInt(e.target.value, 10) }));
$("step-back").addEventListener("click", () => send({ type: "step", delta: -1 }));
$("step-fwd").addEventListener("click", () => send({ type: "step", delta: 1 }));
$("recompute").addEventListener("click", () => send({ type: "recompute_no_cache" }));
$("oracle").addEventListener("click", () => send({ type: "reference_check" }));
$("modal-close").addEventListener("click", () => $("modal").classList.add("hidden"));

$("mode-orbit").addEventListener("click", () => setMode("orbit"));
$("mode-drag").addEventListener("click", () => setMode("drag"));
function setMode(m) {
  interactionMode = m;
  $("mode-orbit").classList.toggle("on", m === "orbit");
  $("mode-drag").classList.toggle("on", m === "drag");
}
$("nudge-left").addEventListener("click", () => send({ type: "nudge_head", roll: 0.12 }));
$("nudge-right").addEventListener("click", () => send({ type: "nudge_head", roll: -0.12 }));
$("nudge-up").addEventListener("click", () => send({ type: "nudge_head", pitch: 0.12 }));
$("nudge-down").addEventListener("click", () => send({ type: "nudge_head", pitch: -0.12 }));
$("zoom-in").addEventListener("click", () => send({ type: "zoom", factor: 0.85 }));
$("zoom-out").addEventListener("click", () => send({ type: "zoom", factor: 1.18 }));
$("save-view").addEventListener("click", () => {
  const name = prompt("视点名称", "paper_observation");
  if (name) send({ type: "save_view", name });
});
$("restore-view").addEventListener("click", () =>
  send({ type: "restore_view", name: $("view-select").value || "paper_observation" }));

// ------------------------------------------------------- flipbook controls
$("play-album").addEventListener("click", () => setFlipMode("album"));
$("play-public").addEventListener("click", () => setFlipMode("public"));
$("flip-prev").addEventListener("click", () => flipStep(-1));
$("flip-next").addEventListener("click", () => flipStep(1));
$("flip-play").addEventListener("click", flipPlayToggle);

// ------------------------------------------------------- internal markers
function setInternalVisible(show) {
  document.body.classList.toggle("show-internal", show);
  $("marker-toggle").classList.toggle("on", show);
  $("marker-toggle").textContent = show ? "内部标记：展开" : "内部标记：收起";
}
$("marker-toggle").addEventListener("click", () =>
  setInternalVisible(!document.body.classList.contains("show-internal")));

// ------------------------------------------------------ pointer interactions
(function pointer() {
  const host = $("svg-host");
  let dragging = false;
  let last = null;
  host.addEventListener("pointerdown", (e) => {
    dragging = true;
    last = { x: e.clientX, y: e.clientY };
    host.setPointerCapture(e.pointerId);
  });
  host.addEventListener("pointermove", (e) => {
    if (!dragging || !last) return;
    const dx = e.clientX - last.x, dy = e.clientY - last.y;
    if (interactionMode === "orbit") {
      send({ type: "orbit", az: dx * 0.4, el: dy * 0.35 });
    }
    last = { x: e.clientX, y: e.clientY };
  });
  host.addEventListener("pointerup", (e) => {
    if (!dragging) return;
    dragging = false;
    if (interactionMode === "drag" && last) {
      const rect = host.getBoundingClientRect();
      const svg = host.querySelector("svg");
      const scaleX = svg ? svg.viewBox.baseVal.width / rect.width : 1;
      const scaleY = svg ? svg.viewBox.baseVal.height / rect.height : 1;
      send({
        type: "drag_head",
        x: (e.clientX - rect.left) * scaleX,
        y: (e.clientY - rect.top) * scaleY,
        width: svg ? svg.viewBox.baseVal.width : 720,
        height: svg ? svg.viewBox.baseVal.height : 520,
      });
    }
    last = null;
  });
  host.addEventListener("wheel", (e) => {
    e.preventDefault();
    send({ type: "zoom", factor: e.deltaY > 0 ? 1.12 : 0.9 });
  }, { passive: false });
})();

connect();
