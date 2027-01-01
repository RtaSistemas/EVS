/* ============================================================
   EmuPipeline Control Center — areas.js
   Uma área por vez (o endereço guarda qual: #imagens…) e o tema claro/escuro.
   ============================================================ */
"use strict";

const AREAS = {
  executar: "run", imagens: "images", catalogo: "catalog", resultados: "results", ferramentas: "system",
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
  syncPreviewWidth();  // escondida, a imagem media zero
}

function drawThemeButton() {
  $("#btn-theme").textContent = document.documentElement.dataset.theme === "light" ? "Tema escuro" : "Tema claro";
}

function toggleTheme() {
  const root = document.documentElement;
  if (root.dataset.theme === "light") delete root.dataset.theme;
  else root.dataset.theme = "light";
  try { localStorage.setItem(THEME_KEY, root.dataset.theme || "dark"); } catch { /* vale só nesta página */ }
  drawThemeButton();
}

function bindAreas() {
  window.addEventListener("hashchange", () => showArea());
  // No clique a área troca na hora; o endereço (e o "voltar") muda logo depois, sozinho.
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
