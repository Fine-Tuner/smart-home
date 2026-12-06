// Room-by-room airflow on the home's drawing (partials/plan.html, /runs/{id}/airflow, airlab/roomflow.py).
// Dots stream along the path the air takes; each room's warm tint is the share of old air still in it, played
// from the moment the windows open. Tapping a window opens or closes it; tapping a room opens or closes its door.
// The server solves each combination; this file only draws it. Reduced motion: no moving dots, the time still
// scrubs.

const NS = "http://www.w3.org/2000/svg";
const PLAY_MS = 9000;
const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const el = (name, attrs, parent) => {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  parent?.appendChild(node);
  return node;
};

const along = (path, f) => {
  // point at fraction f (0-1) of a polyline's length
  const segs = path.slice(1).map((p, i) => Math.hypot(p[0] - path[i][0], p[1] - path[i][1]));
  const total = segs.reduce((s, x) => s + x, 0);
  let d = f * total;
  for (let i = 0; i < segs.length; i += 1) {
    if (d <= segs[i] || i === segs.length - 1) {
      const t = segs[i] ? d / segs[i] : 0;
      return [
        path[i][0] + (path[i + 1][0] - path[i][0]) * t,
        path[i][1] + (path[i + 1][1] - path[i][1]) * t,
      ];
    }
    d -= segs[i];
  }
  return path[path.length - 1];
};

const lengthOf = (path) =>
  path.slice(1).reduce((s, p, i) => s + Math.hypot(p[0] - path[i][0], p[1] - path[i][1]), 0);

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
  let dots = [];
  let overlays = [];
  let pct = [];
  let started = 0;
  let playing = false;

  const showTime = (i) => {
    range.value = String(i);
    clock.textContent = `${Math.round(data.times[i])}분`;
    data.rooms.forEach((r, k) => {
      overlays[k].setAttribute("fill-opacity", String((r.old[i] * 0.55).toFixed(3)));
      pct[k].textContent = `${Math.round((1 - r.old[i]) * 100)}%`;
    });
  };

  const frame = (now) => {
    if (!svg.isConnected) return; // the card was swapped for a newer one
    if (playing) {
      const f = Math.min(1, (now - started) / PLAY_MS);
      showTime(Math.round(f * (data.times.length - 1)));
      if (f >= 1) playing = false;
    }
    for (const d of dots) {
      d.phase = (d.phase + (still ? 0 : d.speed)) % 1;
      const [x, y] = along(d.path, d.phase);
      d.node.setAttribute("cx", x.toFixed(2));
      d.node.setAttribute("cy", y.toFixed(2));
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
          { x: r.x, y: r.y, width: r.w, height: r.h, class: "airflow__old", "fill-opacity": 0.55 },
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
    const layer = el("g", { class: "airflow__dots", "aria-hidden": "true" }, svg);
    dots = [];
    for (const link of data.links) {
      const n = Math.max(1, Math.min(6, Math.round(link.q / 700)));
      const len = lengthOf(link.path) || 1;
      const speed = Math.min(0.03, Math.max(0.004, link.q / 9000 / len)); // share of the path per frame
      for (let k = 0; k < n; k += 1) {
        dots.push({
          path: link.path,
          phase: k / n,
          speed,
          node: el("circle", { r: 0.9, class: "airflow__dot" }, layer),
        });
      }
    }
    range.max = String(data.times.length - 1);
    const wind = data.wind.guessed
      ? `바람 방향 모름 · ${data.wind.speed}m/s로 그렸어요`
      : `바람 ${data.wind.dir_ko} ${data.wind.speed}m/s`;
    summary.textContent = `${data.summary} (${wind}${data.own ? "" : " · 기본 모양 기준"})`;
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
