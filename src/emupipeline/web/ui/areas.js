/* ============================================================
   EmuPipeline Control Center — areas.js
   One area at a time (the address keeps it: #pictures…) and the light/dark theme.
   ============================================================ */
"use strict";

const AREAS = {
  run: "run", pictures: "images", catalog: "catalog", results: "results", tools: "system",
};

function showArea(hash = location.hash) {
  const area = AREAS[hash.slice(1)] || "run";
  for (const name of Object.values(AREAS)) {
    $(`#view-${name}`).classList.toggle("hidden", name !== area);
    const link = $(`#nav-${name}`);
    if (name === area) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `${$(`#view-${area}`).getAttribute("aria-label")} · EmuPipeline`;
  syncPreviewWidth();  // a hidden picture had a width of zero
}

function drawThemeButton() {
  $("#btn-theme").textContent = document.documentElement.dataset.theme === "light" ? "Dark theme" : "Light theme";
}

function toggleTheme() {
  const root = document.documentElement;
  if (root.dataset.theme === "light") delete root.dataset.theme;
  else root.dataset.theme = "light";
  try { localStorage.setItem(THEME_KEY, root.dataset.theme || "dark"); } catch { /* only for this page */ }
  drawThemeButton();
}

function bindAreas() {
  window.addEventListener("hashchange", () => showArea());
  // The click changes the area at once; then the browser changes the address (and its "back").
  for (const link of document.querySelectorAll("#nav a")) {
    link.addEventListener("click", (e) => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey) showArea(link.hash); });
  }
  $("#btn-theme").addEventListener("click", toggleTheme);
  drawThemeButton();
  new ResizeObserver(() => {
    document.documentElement.style.setProperty("--header-h", `${$("#header").offsetHeight}px`);
  }).observe($("#header"));
  showArea();
}
