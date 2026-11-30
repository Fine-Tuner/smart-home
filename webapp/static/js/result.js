// Result page: poll the run until each part is done, then swap in the server-rendered fragment.
// Without JS a manual reload shows the same result, with every list shown and cards opening by link.
const root = document.querySelector("[data-run]");
const tabs = document.querySelector("[data-tabs]");
let tab = "heat";

// One list at a time: 난방 / 공기질 / 맞교환. Panels come from swapped fragments, so re-apply after each swap.
const showTab = (name) => {
  tab = name;
  for (const button of tabs?.querySelectorAll("[data-tab]") ?? []) {
    button.setAttribute("aria-pressed", String(button.dataset.tab === name));
  }
  for (const panel of document.querySelectorAll("[data-panel]")) {
    panel.hidden = !panel.dataset.panel.split(" ").includes(name);
  }
};
const POLL_MS = 2000;

const swap = async (runId, part, state) => {
  const slot = document.querySelector(`[data-part-slot="${part}"]`);
  if (!slot) return;
  const response = await fetch(`/runs/${runId}/part/${part}`);
  if (!response.ok) return;
  slot.innerHTML = await response.text();
  slot.dataset.state = state;
  showTab(tab);
};

const poll = async (runId) => {
  let status;
  try {
    const response = await fetch(`/api/runs/${runId}`, { cache: "no-store" });
    status = await response.json();
  } catch {
    setTimeout(() => poll(runId), POLL_MS * 2);
    return;
  }
  const heatSlot = document.querySelector('[data-part-slot="heat"]');
  if (
    status.heat !== "queued" &&
    status.heat !== "running" &&
    heatSlot?.dataset.state !== status.heat
  ) {
    // The summary panel depends on the heating result too: reload once, cheaply, while air is still running.
    location.reload();
    return;
  }
  const airSlot = document.querySelector('[data-part-slot="air"]');
  if (
    status.air !== "queued" &&
    status.air !== "running" &&
    airSlot?.dataset.state !== status.air
  ) {
    await swap(runId, "air", status.air);
    await swap(runId, "top", status.air);
  }
  if (!status.done) setTimeout(() => poll(runId), POLL_MS);
};

if (root) {
  if (tabs) {
    tabs.hidden = false;
    tabs.addEventListener("click", (event) => {
      const button = event.target.closest("[data-tab]");
      if (button) showTab(button.dataset.tab);
    });
    showTab(tab);
  }
  const pending = [...document.querySelectorAll("[data-part-slot]")].some(
    (slot) => slot.dataset.state === "queued" || slot.dataset.state === "running",
  );
  if (pending) poll(root.dataset.run);
}
