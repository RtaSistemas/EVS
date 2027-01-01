/* ============================================================
   EmuPipeline Control Center — triage.js  (EVS-WO-007 T3)
   Triagem de imagens com miniaturas. As miniaturas vêm do servidor
   (/api/triage/thumb); a CSP do painel bloqueia file://.
   ============================================================ */
"use strict";

const TRIAGE_TITLES = { broken: "Estragadas", blank: "Vazias", blurry: "Borradas", small: "Pequenas", pixel_art: "Pixel art" };

function thumbCell(item, withPicture = true) {
  const name = item.path; // com a pasta: covers/ e screenshots/ têm o mesmo nome
  return el("figure", { class: "tri-item", title: item.path },
    !withPicture ? null : el("img", { src: `/api/triage/thumb?path=${encodeURIComponent(item.path.toWellFormed())}`, alt: name, loading: "lazy", width: 160, height: 120 }),
    el("figcaption", { class: "mono" }, name, item.size ? el("br") : null, item.size || ""));
}

async function loadTriage() {
  let data;
  try { data = await api("/api/triage"); } catch (e) { $("#tri-summary").textContent = e.message; return; }
  const sum = $("#tri-summary");
  if (!data.report) {
    sum.textContent = "Nenhuma triagem ainda. Rode o step 15 (Triagem de imagens).";
    $("#btn-tri-open").disabled = true;
    return;
  }
  const c = data.counts;
  const outside = data.outside
    ? `${data.outside} imagem(ns) do relatório são de outra pasta de imagens: rode o step 15 de novo.` : "";
  const parts = Object.entries(TRIAGE_TITLES).filter(([k]) => c[k]).map(([k, t]) => `${t.toLowerCase()}: ${c[k]}`);
  if (c.duplicate) parts.push(`duplicadas: ${data.groups_total} grupo(s)`);
  sum.textContent = [parts.join(" · ") || (outside ? "" : "Nada a apontar."), outside].filter(Boolean).join(" ");
  $("#btn-tri-open").disabled = false;
  cmdState.triage = data;
}

function closeTriage() {
  $("#tri-overlay").classList.add("hidden");
  restoreFocus("tri");
}

function openTriage() {
  const data = cmdState.triage;
  if (!data) return;
  rememberOpener("tri");
  const body = $("#tri-body");
  body.replaceChildren(el("p", { class: "hint", text: `Relatório ${data.report}. A triagem só relata: nada foi alterado. Decida você o que fazer com cada imagem.` }));
  if (data.groups.length) {
    const shown = data.groups_total > data.groups.length ? ` — mostrando ${data.groups.length}` : "";
    body.append(el("h3", { class: "tri-h", text: `Duplicadas (${data.groups_total} grupos)${shown}` }));
    for (const g of data.groups) {
      body.append(el("div", { class: "tri-group" }, ...g.map((i) => thumbCell(i))));
    }
  }
  for (const [cls, title] of Object.entries(TRIAGE_TITLES)) {
    const items = data.items[cls] || [];
    if (!items.length) continue;
    const more = data.counts[cls] > items.length ? ` — mostrando ${items.length}` : "";
    body.append(el("h3", { class: "tri-h", text: `${title} (${data.counts[cls]})${more}` }),
      el("div", { class: "tri-grid" }, ...items.map((i) => thumbCell(i, cls !== "broken"))));
  }
  $("#tri-overlay").classList.remove("hidden");
  $("#btn-tri-close").focus();
}

function bindTriage() {
  $("#btn-tri-open").addEventListener("click", openTriage);
  $("#btn-tri-refresh").addEventListener("click", loadTriage);
  $("#btn-tri-close").addEventListener("click", closeTriage);
}
