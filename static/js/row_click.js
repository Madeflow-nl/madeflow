(() => {
  if (window.__ROW_CLICK_V1_LOADED__) return;
  window.__ROW_CLICK_V1_LOADED__ = true;

console.log("[row-click] loaded v1");

document.addEventListener("click", (e) => {
    // niet kapot maken: als je op echte controls klikt, geen navigatie
    if (e.target.closest("a, button, input, select, textarea, label, [data-no-row-click]")) return;

    const row = e.target.closest("tr[data-row-href]");
    if (!row) return;

    window.location.href = row.dataset.rowHref;
}, true);

})();
