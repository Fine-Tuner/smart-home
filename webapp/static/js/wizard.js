// Question wizard, phone-first: one question per screen, a pinned bar (이전 / 결과 보기 / 다음),
// a checkpoint after the required four, and the back button stepping through questions.
// Without JS every step is visible and the form still submits.
const form = document.querySelector("[data-wizard]");
const stepper = document.querySelector("[data-stepper]");
const bar = document.querySelector("[data-wizard-bar]");
const AUTO_NEXT_MS = 250;

if (form && stepper && bar) {
  const steps = [...form.querySelectorAll("[data-step]")];
  const pages = [...form.querySelectorAll("[data-page]")];
  const labels = [...stepper.querySelectorAll("[data-step-label]")];
  const count = stepper.querySelector("[data-count]");
  const prevButton = bar.querySelector("[data-prev]");
  const nextButton = bar.querySelector("[data-next]");
  const submitButton = bar.querySelector("[data-submit]");
  let current = 0;
  let depth = 0; // pages pushed onto history since load: "이전" goes back through them

  const isCheckpoint = (page) => page.hasAttribute("data-checkpoint");

  const show = (index, { push = false, focus = true } = {}) => {
    current = Math.max(0, Math.min(index, pages.length - 1));
    const page = pages[current];
    const stepIndex = steps.findIndex((step) => step.contains(page));
    pages.forEach((p, i) => {
      p.hidden = i !== current;
    });
    steps.forEach((step, i) => {
      step.hidden = i !== stepIndex;
    });
    labels.forEach((label, i) => {
      label.classList.toggle("stepper__item--current", i === stepIndex);
      label.classList.toggle("stepper__item--done", i < stepIndex);
      label.toggleAttribute("aria-current", i === stepIndex);
    });
    const inStep = pages.filter((p) => steps[stepIndex].contains(p) && !isCheckpoint(p));
    count.textContent = isCheckpoint(page)
      ? "필수 4개 완료"
      : `${labels[stepIndex].textContent} ${inStep.indexOf(page) + 1} / ${inStep.length}`;
    const last = current === pages.length - 1;
    prevButton.hidden = current === 0;
    nextButton.hidden = last || isCheckpoint(page);
    submitButton.hidden = isCheckpoint(page);
    submitButton.classList.toggle("button--primary", last);
    if (push) {
      history.pushState({ page: current }, "", `#${page.dataset.page}`);
      depth += 1;
    }
    if (focus) {
      window.scrollTo({ top: 0 });
      const heading = page.querySelector("legend, h2");
      heading?.setAttribute("tabindex", "-1");
      heading?.focus({ preventScroll: true });
    }
  };

  const pageValid = () => {
    const required = [...pages[current].querySelectorAll("input[required]")];
    const invalid = required.find((input) => !input.checkValidity());
    if (invalid) {
      invalid.reportValidity();
      return false;
    }
    return true;
  };

  const next = () => {
    if (pageValid()) show(current + 1, { push: true });
  };

  const prev = () => {
    if (depth > 0) history.back();
    else show(current - 1);
  };

  form.addEventListener("click", (event) => {
    const target = event.target instanceof HTMLElement ? event.target : null;
    if (target?.closest("[data-next]")) next();
    if (target?.closest("[data-prev]")) prev();
    // "결과 보기" with a required answer missing: open that question ourselves, before the browser
    // validates (it cannot point at answers on hidden pages).
    const submit = target?.closest('button[type="submit"]');
    if (submit instanceof HTMLButtonElement && !submit.formNoValidate) {
      const missing = [...form.querySelectorAll("input[required]")].find(
        (input) => !input.checkValidity(),
      );
      if (missing) {
        event.preventDefault();
        const index = pages.findIndex((page) => page.contains(missing));
        if (index >= 0 && index !== current) show(index, { push: true, focus: false });
        missing.reportValidity();
      }
    }
  });

  // Picking an answer moves on, like an app. The year page needs typing, so it waits for "다음".
  form.addEventListener("change", (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== "radio") return;
    const index = current;
    if (index >= pages.length - 1 || !pages[index].contains(input)) return;
    setTimeout(() => {
      if (current === index) next();
    }, AUTO_NEXT_MS);
  });

  window.addEventListener("popstate", (event) => {
    if (typeof event.state?.page !== "number") return;
    depth = Math.max(0, depth - 1);
    show(event.state.page);
  });

  // A required answer missing on another page: open the first such page so the browser can point at it.
  // One submit fires "invalid" for every missing answer; only the first one moves the page.
  let jumped = false;
  form.addEventListener(
    "invalid",
    (event) => {
      if (jumped) return;
      jumped = true;
      setTimeout(() => {
        jumped = false;
      });
      const index = pages.findIndex((page) => page.contains(event.target));
      if (index >= 0 && index !== current) show(index, { focus: false });
    },
    true,
  );

  // Open the page that holds a linked question (#q-door from "narrow the range").
  const linked = location.hash ? document.getElementById(location.hash.slice(1)) : null;
  const start = linked ? pages.findIndex((page) => page.contains(linked)) : 0;
  for (const group of form.querySelectorAll("details.group")) group.open = true;
  form.classList.add("wizard--paged");
  stepper.hidden = false;
  bar.hidden = false;
  show(start < 0 ? 0 : start, { focus: false });
  history.replaceState({ page: current }, "");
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
      // the complex's heating system (K-apt), when known, fills the "난방 방식" answer
      const heating = form?.querySelector(`[name="heating"][value="${pick.dataset.heating}"]`);
      if (pick.dataset.heating && heating instanceof HTMLInputElement) heating.checked = true;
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
