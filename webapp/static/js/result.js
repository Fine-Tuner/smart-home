// Result page: poll the run until each part is done, then swap in the server-rendered fragment.
// Without JS a manual reload shows the same result.
const root = document.querySelector("[data-run]");
const POLL_MS = 2000;

const swap = async (runId, part, state) => {
  const slot = document.querySelector(`[data-part-slot="${part}"]`);
  if (!slot) return;
  const response = await fetch(`/runs/${runId}/part/${part}`);
  if (!response.ok) return;
  slot.innerHTML = await response.text();
  slot.dataset.state = state;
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
  const pending = [...document.querySelectorAll("[data-part-slot]")].some(
    (slot) => slot.dataset.state === "queued" || slot.dataset.state === "running",
  );
  if (pending) poll(root.dataset.run);
}
