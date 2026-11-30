// Sheets open on :target (CSS), so they work without JS. This adds what an app sheet needs:
// focus moves in and back out, Escape and the close link go back instead of piling up history.
let opener = null;
let openedHere = false;

const current = () => {
  const id = decodeURIComponent(location.hash.slice(1));
  const el = id ? document.getElementById(id) : null;
  return el?.classList.contains("sheet") ? el : null;
};

const close = () => {
  if (!current()) return;
  if (openedHere) history.back();
  else location.replace("#close");
};

export const initSheets = () => {
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[href^='#']");
    if (!link) return;
    if (link.hasAttribute("data-close")) {
      event.preventDefault();
      close();
      return;
    }
    const target = document.getElementById(link.hash.slice(1));
    if (target?.classList.contains("sheet")) {
      opener = link;
      openedHere = true;
    }
  });

  window.addEventListener("hashchange", () => {
    const sheet = current();
    if (sheet) {
      sheet.focus({ preventScroll: true });
      return;
    }
    openedHere = false;
    opener?.focus({ preventScroll: true });
    opener = null;
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });

  current()?.focus({ preventScroll: true });
};
