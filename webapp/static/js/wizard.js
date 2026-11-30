// Question wizard: shows one step at a time. Without JS every step is visible and the form still submits.
const form = document.querySelector("[data-wizard]");
const stepper = document.querySelector("[data-stepper]");

if (form && stepper) {
  const steps = [...form.querySelectorAll("[data-step]")];
  const labels = [...stepper.querySelectorAll("[data-step-label]")];
  let current = 0;

  const show = (index, focus = true) => {
    current = Math.max(0, Math.min(index, steps.length - 1));
    steps.forEach((step, i) => {
      step.hidden = i !== current;
    });
    labels.forEach((label, i) => {
      label.classList.toggle("stepper__item--current", i === current);
      label.classList.toggle("stepper__item--done", i < current);
      label.toggleAttribute("aria-current", i === current);
    });
    if (focus) {
      steps[current].querySelector("h2")?.setAttribute("tabindex", "-1");
      steps[current].querySelector("h2")?.focus();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };

  const stepValid = () => {
    const required = [...steps[current].querySelectorAll("input[required]")];
    const invalid = required.find((input) => !input.checkValidity());
    if (invalid) {
      invalid.reportValidity();
      return false;
    }
    return true;
  };

  form.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.closest("[data-next]") && stepValid()) show(current + 1);
    if (target.closest("[data-prev]")) show(current - 1);
  });

  // A required answer missing in a hidden step: open that step so the browser can point at it.
  form.addEventListener(
    "invalid",
    (event) => {
      const index = steps.findIndex((step) => step.contains(event.target));
      if (index >= 0 && index !== current) show(index, false);
    },
    true,
  );

  // Open the step that holds a linked question (#q-door from "narrow the range").
  const linked = location.hash ? document.querySelector(location.hash) : null;
  const start = linked ? steps.findIndex((step) => step.contains(linked)) : 0;
  stepper.hidden = false;
  show(start < 0 ? 0 : start, false);
  linked?.scrollIntoView({ block: "center" });
}

// Complex finder: live results while typing; picking one fills the completion year in place.
const finderInput = document.querySelector("[data-finder-input]");
const finderResults = document.querySelector("[data-finder-results]");
const complexInput = document.querySelector("[data-complex]");
const builtInput = document.querySelector("[data-built]");
const eraHint = document.querySelector("[data-era-hint]");

const debounce = (fn, ms) => {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
};

const updateEraHint = async () => {
  if (!eraHint || !builtInput) return;
  const era = form?.querySelector('[name="era"]:checked, select[name="era"]')?.value ?? "";
  const params = new URLSearchParams({ built: builtInput.value.trim(), era });
  try {
    const response = await fetch(`/api/era?${params}`);
    if (response.ok) eraHint.textContent = (await response.json()).hint;
  } catch {
    // keep the server-rendered hint
  }
};

if (finderInput && finderResults) {
  const search = debounce(async () => {
    const q = finderInput.value.trim();
    if (q.length < 2) return;
    const response = await fetch(`/start/finder?${new URLSearchParams({ q })}`);
    if (response.ok) finderResults.innerHTML = await response.text();
  }, 250);

  finderInput.addEventListener("input", search);
  finderInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      search();
    }
  });

  finderResults.addEventListener("click", (event) => {
    const target = event.target instanceof HTMLElement ? event.target : null;
    const pick = target?.closest("[data-pick]");
    const unpick = target?.closest("[data-unpick]");
    if (pick instanceof HTMLButtonElement) {
      event.preventDefault();
      complexInput.value = pick.dataset.pick;
      if (pick.dataset.built) builtInput.value = pick.dataset.built;
      const picked = document.createElement("div");
      picked.className = "picked";
      const label = document.createElement("span");
      label.className = "stack stack--tight";
      label.innerHTML = pick.innerHTML;
      picked.append(label);
      const clear = document.createElement("button");
      clear.type = "button";
      clear.className = "button button--ghost";
      clear.dataset.unpick = "";
      clear.textContent = "지우기";
      picked.append(clear);
      finderResults.replaceChildren(picked);
      finderInput.value = "";
      updateEraHint();
      builtInput.focus();
    } else if (unpick) {
      event.preventDefault();
      complexInput.value = "";
      finderResults.replaceChildren();
    }
  });
}

if (builtInput) {
  builtInput.addEventListener("input", debounce(updateEraHint, 300));
  builtInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
  });
  form?.addEventListener("change", (event) => {
    if (event.target instanceof HTMLElement && event.target.getAttribute("name") === "era")
      updateEraHint();
  });
}
