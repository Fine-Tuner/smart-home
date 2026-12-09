// Room-by-room airflow on the home's drawing (partials/plan.html, /runs/{id}/airflow, airlab/roomflow.py).
// Pixel chevrons light up along the way the air takes; each room's warm tint is the share of old air still in it, played
// from the moment the windows open. Tapping a window opens or closes it; tapping a room opens or closes its door.
// The server solves each combination; this file only draws it. Reduced motion: the chevrons stay still, the
// time still scrubs.

const NS = "http://www.w3.org/2000/svg";
const PLAY_MS = 9000;
const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const el = (name, attrs, parent) => {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  parent?.appendChild(node);
  return node;
};

export const initAirflow = (root) => {
  const box = root.querySelector("[data-airflow]");
  if (!box) return;
  const svg = box.querySelector("[data-af-svg]");
  const bar = box.querySelector("[data-af-bar]");
  const range = box.querySelector("[data-af-time]");
  const clock = box.querySelector("[data-af-clock]");
  const summary = box.querySelector("[data-af-summary]");
  const state = { open: null, shut: [] };
  let data = null;
  let overlays = [];
  let pct = [];
  let started = 0;
  let playing = false;

  const showTime = (i) => {
    range.value = String(i);
    clock.textContent = `${Math.round(data.times[i])}분 뒤`;
    data.rooms.forEach((r, k) => {
      overlays[k].setAttribute("fill-opacity", String((r.old[i] * 0.85).toFixed(3))); // warm while the air is old
      // a drawn plan shows how much air changed, to 10%; on a stand-in shape the tint alone says it
      if (data.own) pct[k].textContent = `${Math.round((1 - r.old[i]) * 10) * 10}%`;
    });
  };

  const frame = (now) => {
    if (!svg.isConnected) return; // the card was swapped for a newer one
    if (playing) {
      const f = Math.min(1, (now - started) / PLAY_MS);
      showTime(Math.round(f * (data.times.length - 1)));
      if (f >= 1) playing = false;
    }
    requestAnimationFrame(frame);
  };

  const build = () => {
    svg.replaceChildren();
    svg.setAttribute("viewBox", data.view);
    overlays = [];
    pct = [];
    for (const r of data.rooms) {
      const g = el(
        "g",
        { class: `airflow__room${r.door ? " airflow__room--door" : ""}`, "data-room": r.id },
        svg,
      );
      el("rect", { x: r.x, y: r.y, width: r.w, height: r.h, class: "plan__room" }, g);
      overlays.push(
        el(
          "rect",
          { x: r.x, y: r.y, width: r.w, height: r.h, class: "airflow__old", "fill-opacity": 0.85 },
          g,
        ),
      );
      el(
        "text",
        {
          x: r.x + r.w / 2,
          y: r.y + r.h / 2 - 0.6,
          "text-anchor": "middle",
          "font-size": 3,
          class: "plan__name",
        },
        g,
      ).textContent = r.name;
      pct.push(
        el(
          "text",
          {
            x: r.x + r.w / 2,
            y: r.y + r.h / 2 + 3.4,
            "text-anchor": "middle",
            "font-size": 2.8,
            class: "airflow__pct",
          },
          g,
        ),
      );
      if (r.shut) {
        el(
          "text",
          {
            x: r.x + r.w / 2,
            y: r.y + r.h / 2 + 6.6,
            "text-anchor": "middle",
            "font-size": 2.2,
            class: "airflow__pct",
          },
          g,
        ).textContent = "문 닫힘";
      }
    }
    for (const w of data.walls) {
      el(
        "line",
        {
          x1: w.x1,
          y1: w.y1,
          x2: w.x2,
          y2: w.y2,
          class: `plan__wall plan__wall--${w.kind}`,
          "stroke-width": w.kind === "out" ? 1 : 1.4,
          "stroke-linecap": "square",
        },
        svg,
      );
    }
    for (const w of data.windows) {
      const g = el(
        "g",
        {
          class: `airflow__win${w.open ? " airflow__win--open" : ""}`,
          "data-win": w.id,
          role: "button",
          tabindex: "0",
          "aria-pressed": String(w.open),
          "aria-label": `${w.label} ${w.open ? "닫기" : "열기"}`,
        },
        svg,
      );
      el(
        "line",
        { x1: w.x1, y1: w.y1, x2: w.x2, y2: w.y2, class: "plan__hit", "stroke-width": 7 },
        g,
      );
      el(
        "line",
        {
          x1: w.x1,
          y1: w.y1,
          x2: w.x2,
          y2: w.y2,
          class: "airflow__glass",
          "stroke-width": 1.8,
          "stroke-linecap": "round",
        },
        g,
      );
    }
    // a small compass in the corner, so "동쪽에서 바람" can be found on the drawing
    if (data.compass) {
      const c = data.compass;
      const g = el("g", { class: "plan__compass", "aria-hidden": "true" }, svg);
      el("circle", { cx: c.cx, cy: c.cy, r: 5, fill: "none", "stroke-width": 0.4 }, g);
      el(
        "line",
        { x1: c.cx, y1: c.cy, x2: c.nx, y2: c.ny, "stroke-width": 0.8, "stroke-linecap": "round" },
        g,
      );
      el(
        "text",
        {
          x: c.cx + (c.nx - c.cx) * 1.6,
          y: c.cy + (c.ny - c.cy) * 1.6 + 1,
          "text-anchor": "middle",
          "font-size": 2.6,
        },
        g,
      ).textContent = "N";
    }
    // pixel chevrons along each way the air takes, lighting up one after another (webapp/chevrons.py)
    const layer = el("g", { class: "airflow__chevs", "aria-hidden": "true" }, svg);
    for (const c of data.chevrons) {
      const node = el(
        "path",
        {
          d: data.sprites[c.sprite],
          class: "plan__chev",
          transform: `translate(${c.x} ${c.y}) rotate(${c.rot})`,
        },
        layer,
      );
      node.style.animationDelay = `${(c.i * 0.12 - 3).toFixed(2)}s`; // in turn along each way
      node.style.animationDuration = `${c.dur}s`;
    }
    range.max = String(data.times.length - 1);
    // the scale under the track: its end, and a mark at the minutes the card recommends
    const end = data.times[data.times.length - 1];
    box.querySelector("[data-af-end]").textContent = `${Math.round(end)}분`;
    const mark = box.querySelector("[data-af-mark]");
    const want = Number(box.dataset.openMin);
    if (want > 0 && want <= end) {
      mark.style.left = `${(want / end) * 100}%`;
      mark.textContent = `${want}분`;
      mark.hidden = false;
    }
    summary.textContent = data.summary; // the wind and the stand-in shape are said above the drawing
    showTime(0);
  };

  const play = () => {
    started = performance.now();
    playing = !still;
    if (still) showTime(Math.min(data.times.length - 1, 10)); // 5 minutes
  };

  const load = async () => {
    const qs = new URLSearchParams();
    if (state.open) qs.set("open", state.open.join(","));
    if (state.shut.length) qs.set("shut", state.shut.join(","));
    let response;
    try {
      response = await fetch(`/runs/${box.dataset.run}/airflow?${qs}`);
    } catch {
      return;
    }
    if (!response.ok) return;
    data = await response.json();
    state.open = data.open;
    state.shut = data.shut;
    build();
    play();
  };

  const toggle = (target) => {
    if (!data) return;
    const win = target.closest("[data-win]");
    const room = target.closest("[data-room]");
    if (win) {
      const id = win.dataset.win;
      state.open = state.open.includes(id)
        ? state.open.filter((x) => x !== id)
        : [...state.open, id];
    } else if (room && room.classList.contains("airflow__room--door")) {
      const id = room.dataset.room;
      state.shut = state.shut.includes(id)
        ? state.shut.filter((x) => x !== id)
        : [...state.shut, id];
    } else {
      return;
    }
    load();
  };

  svg.addEventListener("click", (event) => {
    if (event.target instanceof Element) toggle(event.target);
  });
  svg.addEventListener("keydown", (event) => {
    if ((event.key === "Enter" || event.key === " ") && event.target instanceof Element) {
      event.preventDefault();
      toggle(event.target);
    }
  });
  range.addEventListener("input", () => {
    playing = false;
    showTime(Number(range.value));
  });
  box.querySelector("[data-af-play]").addEventListener("click", play);

  box.querySelector("[data-af-fallback]").hidden = true;
  svg.removeAttribute("hidden"); // an SVG element has no `hidden` property
  bar.hidden = false;
  box.querySelector("[data-af-hint]").hidden = false;
  requestAnimationFrame(frame);
  load();
};
