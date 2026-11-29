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

  // Open the step that holds a linked question (#q-door from "narrow the range").
  const linked = location.hash ? document.querySelector(location.hash) : null;
  const start = linked ? steps.findIndex((step) => step.contains(linked)) : 0;
  stepper.hidden = false;
  show(start < 0 ? 0 : start, false);
  linked?.scrollIntoView({ block: "center" });
}
