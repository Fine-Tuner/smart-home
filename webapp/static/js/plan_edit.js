// Plan editor (templates/plan_edit.html, webapp/floorplan.py). Rooms are rectangles in millimetres; the bottom
// edge is the front. Rooms snap to each other's edges so they tile without gaps; the outer part of every side is
// what the household marks as outdoors, the stair/lift core, the neighbour or a corridor. The starting shape comes
// from the gallery (?start=); "flip" mirrors it for the other unit on the same core.

const $ = (sel, root = document) => root.querySelector(sel);
const NS = "http://www.w3.org/2000/svg";
const SNAP = 50;
const MAGNET = 250;
const TOUCH = 60; // rooms closer than this touch (mm), as floorplan.SNAP
const SIDES = ["N", "E", "S", "W"];
const SIDE_KO = { N: "위쪽(뒤)", E: "오른쪽", S: "아래쪽(앞)", W: "왼쪽" };
const OPPOSITE = { N: "S", S: "N", E: "W", W: "E" };
const WIN_H = { S: 2.2, N: 1.2, E: 1.2, W: 1.2 };

const meta = JSON.parse($("#plan-meta").textContent);
const plan = JSON.parse($("#plan-data").textContent);
let selected = null;
let drag = null;
let view = null;

const svg = $("[data-editor-svg]");
const inspector = $("[data-inspector]");
const status = $("[data-status]");

// ---------------------------------------------------------------- geometry
const edge = (r, side) => {
  if (side === "N") return { c: r.y, a: r.x, b: r.x + r.w, axis: "x" };
  if (side === "S") return { c: r.y + r.h, a: r.x, b: r.x + r.w, axis: "x" };
  if (side === "W") return { c: r.x, a: r.y, b: r.y + r.h, axis: "y" };
  return { c: r.x + r.w, a: r.y, b: r.y + r.h, axis: "y" };
};

const outerSegments = (room, side) => {
  const e = edge(room, side);
  const covered = [];
  for (const o of plan.rooms) {
    if (o.id === room.id) continue;
    const f = edge(o, OPPOSITE[side]);
    if (f.axis === e.axis && Math.abs(f.c - e.c) <= TOUCH) {
      const a = Math.max(e.a, f.a);
      const b = Math.min(e.b, f.b);
      if (b > a) covered.push([a, b]);
    }
  }
  covered.sort((p, q) => p[0] - q[0]);
  const free = [];
  let pos = e.a;
  for (const [a, b] of covered) {
    if (a > pos) free.push([pos, a]);
    pos = Math.max(pos, b);
  }
  if (pos < e.b) free.push([pos, e.b]);
  return free.filter(([a, b]) => b - a > TOUCH);
};

const outerLength = (room, side) => outerSegments(room, side).reduce((s, [a, b]) => s + b - a, 0);

const bounds = () => {
  const xs = plan.rooms.flatMap((r) => [r.x, r.x + r.w]);
  const ys = plan.rooms.flatMap((r) => [r.y, r.y + r.h]);
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
};

const fit = () => {
  const b = plan.rooms.length ? bounds() : { x: 0, y: 0, w: 10000, h: 8000 };
  const m = Math.max(b.w, b.h) * 0.12 + 800;
  view = { x: b.x - m, y: b.y - m, w: Math.max(b.w + 2 * m, 8000), h: Math.max(b.h + 2 * m, 6000) };
  svg.setAttribute("viewBox", `${view.x} ${view.y} ${view.w} ${view.h}`);
};

const toMM = (event) => {
  const pt = svg.createSVGPoint();
  pt.x = event.clientX;
  pt.y = event.clientY;
  return pt.matrixTransform(svg.getScreenCTM().inverse());
};

const grid = (v) => Math.round(v / SNAP) * SNAP;

// Snap a moving edge to the nearest edge of another room on the same axis, else to the grid.
const magnet = (v, axis, skip) => {
  let best = null;
  for (const o of plan.rooms) {
    if (o.id === skip) continue;
    for (const e of axis === "x" ? [o.x, o.x + o.w] : [o.y, o.y + o.h]) {
      const d = Math.abs(e - v);
      if (d < MAGNET && (best === null || d < Math.abs(best - v))) best = e;
    }
  }
  return best ?? grid(v);
};

const room = (id) => plan.rooms.find((r) => r.id === id);
const esc = (s) =>
  String(s).replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
  );

// ---------------------------------------------------------------- drawing
const el = (name, attrs, parent) => {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  parent?.appendChild(node);
  return node;
};

const render = () => {
  svg.replaceChildren();
  const unit = view.w / 100; // one hundredth of the view, for strokes and labels
  for (const r of plan.rooms) {
    const g = el(
      "g",
      {
        class: `editor__room editor__room--${r.kind}${r.id === selected ? " editor__room--sel" : ""}`,
        "data-room": r.id,
      },
      svg,
    );
    el("rect", { x: r.x, y: r.y, width: r.w, height: r.h, "stroke-width": unit * 0.25 }, g);
    const t = el(
      "text",
      {
        x: r.x + r.w / 2,
        y: r.y + r.h / 2,
        "text-anchor": "middle",
        "font-size": unit * 2.6,
        class: "editor__label",
      },
      g,
    );
    t.textContent = r.name;
    const a = el(
      "text",
      {
        x: r.x + r.w / 2,
        y: r.y + r.h / 2 + unit * 3.2,
        "text-anchor": "middle",
        "font-size": unit * 2.1,
        class: "editor__area",
      },
      g,
    );
    a.textContent = `${((r.w * r.h) / 1e6).toFixed(1)}㎡`;
  }
  for (const r of plan.rooms) {
    for (const side of SIDES) {
      const e = edge(r, side);
      for (const [a, b] of outerSegments(r, side)) {
        const [x1, y1, x2, y2] = e.axis === "x" ? [a, e.c, b, e.c] : [e.c, a, e.c, b];
        el(
          "line",
          {
            x1,
            y1,
            x2,
            y2,
            class: `editor__wall editor__wall--${r.sides[side]}`,
            "stroke-width": unit * (r.sides[side] === "out" ? 0.7 : 1.1),
          },
          svg,
        );
      }
    }
  }
  plan.windows.forEach((w, i) => {
    const r = room(w.room);
    if (!r) return;
    const e = edge(r, w.side);
    const mid = e.a + w.at * (e.b - e.a);
    const half = Math.min(w.w * 500, (e.b - e.a) / 2);
    const [x1, y1, x2, y2] =
      e.axis === "x" ? [mid - half, e.c, mid + half, e.c] : [e.c, mid - half, e.c, mid + half];
    el(
      "line",
      {
        x1,
        y1,
        x2,
        y2,
        class: `editor__win${w.open ? "" : " editor__win--fixed"}`,
        "stroke-width": unit * 1.3,
        "stroke-linecap": "round",
        "data-window": i,
      },
      svg,
    );
  });
  const sel = room(selected);
  if (sel) {
    for (const corner of ["nw", "ne", "sw", "se"]) {
      const cx = corner.includes("w") ? sel.x : sel.x + sel.w;
      const cy = corner.includes("n") ? sel.y : sel.y + sel.h;
      el("circle", { cx, cy, r: unit * 1.8, class: "editor__handle", "data-handle": corner }, svg);
    }
  }
  const front = el(
    "text",
    {
      x: view.x + view.w / 2,
      y: view.y + view.h - unit * 1.5,
      "text-anchor": "middle",
      "font-size": unit * 2.4,
      class: "editor__edge",
    },
    svg,
  );
  front.textContent = "앞쪽 (거실 창)";
  renderStatus();
};

const renderStatus = () => {
  const heated = plan.rooms.filter((r) => r.kind !== "balcony");
  const area = heated.reduce((s, r) => s + (r.w * r.h) / 1e6, 0);
  const hi = meta.extended === false ? 1.1 : 1.4;
  const ok = area >= 0.9 * meta.area && area <= hi * meta.area;
  let overlap = false;
  plan.rooms.forEach((a, i) =>
    plan.rooms.slice(i + 1).forEach((b) => {
      const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
      const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      if (w > TOUCH && h > TOUCH) overlap = true;
    }),
  );
  status.textContent =
    `방 넓이 합계 ${area.toFixed(1)}㎡ · 전용 ${Math.round(meta.area)}㎡ 집이면 보통 ` +
    `${Math.round(0.9 * meta.area)}–${Math.round(hi * meta.area)}㎡` +
    (ok ? " ✓" : " · 방 크기를 다시 확인해 주세요") +
    (overlap ? " · 겹친 방이 있어요" : "");
  status.classList.toggle("editor__status--warn", !ok || overlap);
  endLabel();
};

// ---------------------------------------------------------------- inspector
const option = (value, label, current) =>
  `<option value="${value}"${value === current ? " selected" : ""}>${label}</option>`;

const renderInspector = () => {
  const r = room(selected);
  if (!r) {
    inspector.innerHTML =
      '<p class="small muted">방을 누르면 이름, 크기, 벽, 창을 고칠 수 있어요.</p>';
    return;
  }
  const kinds = Object.entries(meta.kinds)
    .map(([k, v]) => option(k, v, r.kind))
    .join("");
  const walls = SIDES.filter((s) => outerLength(r, s) > TOUCH)
    .map((s) => {
      const opts = Object.entries(meta.exposure)
        .map(([k, v]) => option(k, v, r.sides[s]))
        .join("");
      return `<label class="editor__row"><span>${SIDE_KO[s]} 벽 ${(outerLength(r, s) / 1000).toFixed(1)}m</span>
        <select class="field__select" data-side="${s}">${opts}</select></label>`;
    })
    .join("");
  const outer = SIDES.filter((s) => outerLength(r, s) > TOUCH);
  const wins = plan.windows
    .map((w, i) => [w, i])
    .filter(([w]) => w.room === r.id)
    .map(([w, i]) => {
      const sides = SIDES.map((s) => option(s, SIDE_KO[s], w.side)).join("");
      return `<div class="editor__win-row" data-win-index="${i}">
        <select class="field__select" data-win-field="side">${sides}</select>
        <label>폭 <input class="field__input editor__num" type="number" step="0.1" min="0.3" max="12" value="${w.w}" data-win-field="w" />m</label>
        <label>위치 <input type="range" min="0" max="1" step="0.05" value="${w.at}" data-win-field="at" /></label>
        <label><input type="checkbox" data-win-field="open"${w.open ? " checked" : ""} /> 열 수 있음</label>
        <button class="button button--small button--ghost" type="button" data-win-delete>삭제</button>
      </div>`;
    })
    .join("");
  inspector.innerHTML = `
    <div class="editor__row">
      <select class="field__select" data-room-field="kind">${kinds}</select>
      <input class="field__input" type="text" maxlength="12" value="${esc(r.name)}" data-room-field="name" aria-label="이름" />
    </div>
    <div class="editor__row">
      <label>폭 <input class="field__input editor__num" type="number" step="0.05" min="0.5" max="25" value="${(r.w / 1000).toFixed(2)}" data-room-field="w" />m</label>
      <label>깊이 <input class="field__input editor__num" type="number" step="0.05" min="0.5" max="25" value="${(r.h / 1000).toFixed(2)}" data-room-field="h" />m</label>
    </div>
    ${walls ? `<p class="plan__legend">바깥에 닿는 벽은 무엇에 닿나요?</p>${walls}` : '<p class="small muted">바깥에 닿는 벽이 없어요.</p>'}
    <p class="plan__legend">창</p>
    ${wins || '<p class="small muted">창이 없어요.</p>'}
    <div class="cluster">
      ${outer.length ? '<button class="button button--small" type="button" data-win-add>창 추가</button>' : ""}
      <button class="button button--small button--ghost" type="button" data-room-delete>방 삭제</button>
    </div>`;
};

inspector.addEventListener("change", (event) => {
  const r = room(selected);
  const t = event.target;
  if (!r || !(t instanceof HTMLElement)) return;
  if (t.dataset.roomField) {
    const f = t.dataset.roomField;
    if (f === "kind") {
      const before = meta.kinds[r.kind];
      r.kind = t.value;
      if (r.name === before) r.name = meta.kinds[r.kind];
    } else if (f === "name") {
      r.name = t.value.trim().slice(0, 12) || meta.kinds[r.kind];
    } else {
      const v = Math.round(Number(t.value) * 1000);
      if (v >= 500 && v <= 25000) r[f] = grid(v);
    }
  } else if (t.dataset.side) {
    r.sides[t.dataset.side] = t.value;
  } else if (t.dataset.winField) {
    const w = plan.windows[Number(t.closest("[data-win-index]").dataset.winIndex)];
    const f = t.dataset.winField;
    if (f === "open") w.open = t.checked;
    else if (f === "side") {
      w.side = t.value;
      w.h = WIN_H[w.side];
    } else if (f === "w") w.w = Math.min(12, Math.max(0.3, Number(t.value) || w.w));
    else w.at = Number(t.value);
  }
  render();
  if (!t.dataset.winField || t.dataset.winField === "side") renderInspector();
});

inspector.addEventListener("input", (event) => {
  const t = event.target;
  if (t instanceof HTMLInputElement && t.dataset.winField === "at") {
    plan.windows[Number(t.closest("[data-win-index]").dataset.winIndex)].at = Number(t.value);
    render();
  }
});

inspector.addEventListener("click", (event) => {
  const t = event.target instanceof Element ? event.target : null;
  const r = room(selected);
  if (!t || !r) return;
  if (t.closest("[data-room-delete]")) {
    plan.rooms = plan.rooms.filter((o) => o.id !== r.id);
    plan.windows = plan.windows.filter((w) => w.room !== r.id);
    selected = null;
  } else if (t.closest("[data-win-delete]")) {
    plan.windows.splice(Number(t.closest("[data-win-index]").dataset.winIndex), 1);
  } else if (t.closest("[data-win-add]")) {
    const side =
      ["S", "N", "E", "W"].find((s) => outerLength(r, s) > TOUCH && r.sides[s] === "out") ??
      SIDES.find((s) => outerLength(r, s) > TOUCH);
    plan.windows.push({ room: r.id, side, at: 0.5, w: 1.5, h: WIN_H[side], open: true });
  } else {
    return;
  }
  render();
  renderInspector();
});

// ---------------------------------------------------------------- pointer
svg.addEventListener("pointerdown", (event) => {
  const p = toMM(event);
  const target = event.target instanceof Element ? event.target : null;
  if (target?.dataset.handle) {
    const r = room(selected);
    drag = { type: "resize", corner: target.dataset.handle, start: p, orig: { ...r } };
  } else if (target?.closest("[data-room]")) {
    selected = target.closest("[data-room]").dataset.room;
    const r = room(selected);
    drag = { type: "move", start: p, orig: { ...r } };
    renderInspector();
  } else {
    selected = null;
    renderInspector();
  }
  if (drag) svg.setPointerCapture(event.pointerId);
  render();
});

let frame = 0;
svg.addEventListener("pointermove", (event) => {
  if (!drag) return;
  const p = toMM(event);
  const dx = p.x - drag.start.x;
  const dy = p.y - drag.start.y;
  const r = room(selected);
  const o = drag.orig;
  if (drag.type === "move") {
    const left = magnet(o.x + dx, "x", r.id);
    const right = magnet(o.x + o.w + dx, "x", r.id);
    r.x = Math.abs(left - (o.x + dx)) <= Math.abs(right - (o.x + o.w + dx)) ? left : right - o.w;
    const top = magnet(o.y + dy, "y", r.id);
    const bottom = magnet(o.y + o.h + dy, "y", r.id);
    r.y = Math.abs(top - (o.y + dy)) <= Math.abs(bottom - (o.y + o.h + dy)) ? top : bottom - o.h;
  } else {
    let x0 = o.x;
    let x1 = o.x + o.w;
    let y0 = o.y;
    let y1 = o.y + o.h;
    if (drag.corner.includes("w")) x0 = magnet(o.x + dx, "x", r.id);
    else x1 = magnet(o.x + o.w + dx, "x", r.id);
    if (drag.corner.includes("n")) y0 = magnet(o.y + dy, "y", r.id);
    else y1 = magnet(o.y + o.h + dy, "y", r.id);
    if (x1 - x0 >= 500 && y1 - y0 >= 500)
      Object.assign(r, { x: x0, y: y0, w: x1 - x0, h: y1 - y0 });
  }
  if (!frame) {
    frame = requestAnimationFrame(() => {
      frame = 0;
      render();
    });
  }
});

const endDrag = () => {
  if (drag) renderInspector();
  drag = null;
};
svg.addEventListener("pointerup", endDrag);
svg.addEventListener("pointercancel", endDrag);

// ---------------------------------------------------------------- tools
$("[data-add-room]").addEventListener("click", () => {
  let n = plan.rooms.length + 1;
  while (room(`r${n}`)) n += 1;
  const r = {
    id: `r${n}`,
    kind: "bed",
    name: meta.kinds.bed,
    x: grid(view.x + view.w / 2 - 1500),
    y: grid(view.y + view.h / 2 - 1500),
    w: 3000,
    h: 3000,
    sides: { N: "out", E: "out", S: "out", W: "out" },
  };
  plan.rooms.push(r);
  selected = r.id;
  render();
  renderInspector();
});

// Mirror the plan left to right: the other unit on the same stair core is the mirror image of this one.
$("[data-flip]").addEventListener("click", () => {
  const b = bounds();
  const swap = { E: "W", W: "E", N: "N", S: "S" };
  for (const r of plan.rooms) {
    r.x = b.x + b.x + b.w - (r.x + r.w);
    r.sides = { N: r.sides.N, S: r.sides.S, E: r.sides.W, W: r.sides.E };
  }
  for (const w of plan.windows) {
    if (w.side === "N" || w.side === "S") w.at = 1 - w.at;
    else w.side = swap[w.side];
  }
  render();
  renderInspector();
});

// End units: the outer stretch of the left or right wall touches outdoors instead of the neighbour.
const endRooms = (side) =>
  plan.rooms.filter(
    (r) => outerLength(r, side) > TOUCH && (r.sides[side] === "nb" || r.sides[side] === "out"),
  );
const endLabel = () => {
  for (const button of document.querySelectorAll("[data-end]")) {
    const side = button.dataset.end;
    const rooms = endRooms(side);
    const outside = rooms.length > 0 && rooms.every((r) => r.sides[side] === "out");
    button.textContent = `${side === "W" ? "왼쪽" : "오른쪽"} 벽: ${outside ? "바깥(끝 세대)" : "옆집"}`;
    button.setAttribute("aria-pressed", String(outside));
  }
};
for (const button of document.querySelectorAll("[data-end]")) {
  button.addEventListener("click", () => {
    const side = button.dataset.end;
    const rooms = endRooms(side);
    const to = rooms.every((r) => r.sides[side] === "out") ? "nb" : "out";
    for (const r of rooms) r.sides[side] = to;
    render();
    renderInspector();
  });
}

$("[data-editor-form]").addEventListener("submit", () => {
  $("[data-plan-field]").value = JSON.stringify(plan);
});

fit();
render();
renderInspector();
