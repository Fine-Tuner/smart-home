// The home's drawing (partials/plan.html): tapping a window in the picture ticks the same window in the list, and
// the save button wakes up once something changed. When the page had no forecast yet, the section is swapped for
// the forecast version. Without JS the list and the save button still work as a plain form.
import { initAirflow } from "./airflow.js";

const bind = (section) => {
  const form = section.querySelector("[data-plan-form]");
  if (!form) return;
  const save = form.querySelector("[data-plan-save]");
  const initial = new FormData(form);
  const same = () => {
    const now = new FormData(form);
    const keys = new Set([...initial.keys(), ...now.keys()]);
    for (const key of keys) {
      if (initial.getAll(key).join(",") !== now.getAll(key).join(",")) return false;
    }
    return true;
  };
  const refresh = () => {
    for (const win of section.querySelectorAll("[data-win]")) {
      const input = form.querySelector(`[data-win-input="${win.dataset.win}"]`);
      const on = Boolean(input?.checked);
      win.classList.toggle("plan__win--on", on);
      win.setAttribute("aria-pressed", String(on));
    }
    if (save) save.disabled = same();
  };
  const toggle = (win) => {
    const input = form.querySelector(`[data-win-input="${win.dataset.win}"]`);
    if (!input) return;
    input.checked = !input.checked;
    refresh();
  };
  section.addEventListener("click", (event) => {
    const win = event.target instanceof Element ? event.target.closest("[data-win]") : null;
    if (win) toggle(win);
  });
  section.addEventListener("keydown", (event) => {
    const win = event.target instanceof Element ? event.target.closest("[data-win]") : null;
    if (!win || (event.key !== "Enter" && event.key !== " ")) return;
    event.preventDefault();
    toggle(win);
  });
  form.addEventListener("change", refresh);
  refresh();
};

const load = async (section) => {
  try {
    const response = await fetch(`/runs/${section.dataset.run}/part/plan`);
    if (!response.ok) return;
    const holder = document.createElement("div");
    holder.innerHTML = await response.text();
    const fresh = holder.querySelector("[data-plan]");
    if (!fresh) return;
    section.replaceWith(fresh);
    bind(fresh);
    initAirflow(fresh);
  } catch {
    // keep the typical-wind version: the page works without it
  }
};

for (const section of document.querySelectorAll("[data-plan]")) {
  bind(section);
  initAirflow(section);
  if ("loading" in section.dataset) load(section);
}
