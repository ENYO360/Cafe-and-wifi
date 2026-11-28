/* Three small helpers. The site still works without JavaScript. */
(() => {
  // 1. Re-run the search as soon as a filter changes.
  const filters = document.getElementById("filters");
  if (filters) {
    filters.querySelectorAll("select, input[type=checkbox]").forEach((el) =>
      el.addEventListener("change", () => filters.requestSubmit()));
  }

  // 2. Ask before anything is deleted.
  document.addEventListener("submit", (event) => {
    const message = event.target.dataset && event.target.dataset.confirm;
    if (message && !window.confirm(message)) event.preventDefault();
  });

  // 3. If a café photo cannot load, show a neutral placeholder instead of a broken image.
  const markBroken = (img) => { const frame = img.closest(".thumb"); if (frame) frame.classList.add("noimg"); };
  document.addEventListener("error", (event) => {
    if (event.target.tagName === "IMG" && event.target.classList.contains("photo")) markBroken(event.target);
  }, true);
  document.querySelectorAll("img.photo").forEach((img) => { if (img.complete && img.naturalWidth === 0) markBroken(img); });
})();
