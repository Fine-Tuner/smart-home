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
  let first = true; // the first load is the recommended windows

  const showTime = (i) => {
    range.value = String(i);
    clock.textContent = `${Math.round(data.times[i])}분 뒤`;
    data.rooms.forEach((r, k) => {
      // three steps read at a glance: still old (strong), about half changed (light), changed (none)
      const old = r.old[i];
      const step = old >= 0.5 ? "still" : "done"; // yellow = still mostly old air
      overlays[k].setAttribute("class", `airflow__old airflow__old--${step}`);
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
          { x: r.x, y: r.y, width: r.w, height: r.h, class: "airflow__old airflow__old--still" },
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
          class: "plan__wall", // one wall colour here: core, neighbour and corridor don't matter for airing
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
      if (end - want <= 4) box.querySelector("[data-af-end]").textContent = ""; // no collision at the end
    }
    // how long for which rooms: the card's minutes cover the rooms on the wind's way; the rest get their own time
    const openMin = Number(box.dataset.openMin) || 0;
    const quick = (r) => r.t90 !== null && r.t90 <= openMin;
    const names = (rs) =>
      rs.length <= 3
        ? rs.map((r) => r.name).join(" · ")
        : `${rs
            .slice(0, 3)
            .map((r) => r.name)
            .join(" · ")} 등 ${rs.length}곳`;
    const fast = data.rooms.filter(quick);
    const slow = data.rooms.filter((r) => !quick(r));
    if (!slow.length) summary.textContent = "바람길을 따라 모든 방 공기가 바뀌어요";
    else {
      const end = data.times[data.times.length - 1];
      const known = slow.every((r) => r.t90 !== null);
      const most = Math.max(...slow.map((r) => r.t90 ?? end));
      const time = known
        ? `${Math.ceil(most / 5) * 5}분쯤 걸려요`
        : `${Math.round(end)}분 넘게 걸려요`;
      const door = slow.some((r) => r.shut) ? " · 방문을 열어 두면 더 빨라요" : "";
      summary.textContent = `${names(slow)}까지 바꾸려면 ${time}${door}`;
    }
    if (first && fast.length && openMin) {
      // the card's sub line, said for the recommended windows only (taps don't rewrite it)
      const cover = fast.length <= 3 ? names(fast) : "바람길의 방들";
      box.closest("[data-plan]").querySelector("[data-af-cover]").textContent =
        `${openMin}분이면 ${cover} 공기가 바뀌어요`;
    }
    first = false;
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
