// Today's weather strip: loaded after the page so a slow forecast service never delays the page itself.
for (const slot of document.querySelectorAll("[data-today]")) {
  const params = new URLSearchParams();
  if (slot.dataset.complex) params.set("complex", slot.dataset.complex);
  if (slot.dataset.era) params.set("era", slot.dataset.era);
  if ("compact" in slot.dataset) params.set("compact", "1");
  fetch(`/today/strip?${params}`)
    .then((response) => (response.ok ? response.text() : ""))
    .then((html) => {
      if (html) slot.innerHTML = html;
    })
    .catch(() => {
      // leave the slot empty: the page works without it
    });
}
