/* ============================================================
   EmuPipeline Control Center — triage.js  (EVS-WO-007 T3)
   Image triage with thumbnails. The thumbnails come from the server
   (/api/triage/thumb); the CSP of the panel blocks file://.
   ============================================================ */
"use strict";

const TRIAGE_TITLES = { broken: "Damaged", blank: "Blank", blurry: "Blurred", small: "Small", pixel_art: "Pixel art" };

function thumbCell(item, withPicture = true) {
  const name = item.path; // with the folder: covers/ and screenshots/ have the same names
  return el("figure", { class: "tri-item", title: item.path },
    !withPicture ? null : el("img", { src: `/api/triage/thumb?path=${encodeURIComponent(item.path.toWellFormed())}`, alt: name, loading: "lazy", width: 160, height: 120 }),
    el("figcaption", { class: "mono" }, name, item.size ? el("br") : null, item.size || ""));
}

async function loadTriage() {
  let data;
  try { data = await api("/api/triage"); } catch (e) { $("#tri-summary").textContent = e.message; return; }
  const sum = $("#tri-summary");
  if (!data.report) {
    sum.textContent = "There is no triage yet. Run the step “Image triage”.";
    $("#btn-tri-open").disabled = true;
    return;
  }
  const c = data.counts;
  const outside = data.outside
    ? `${data.outside} picture(s) of the report are from a different folder of pictures: run the triage again.` : "";
  const parts = Object.entries(TRIAGE_TITLES).filter(([k]) => c[k]).map(([k, t]) => `${t.toLowerCase()}: ${c[k]}`);
  if (c.duplicate) parts.push(`duplicates: ${data.groups_total} group(s)`);
  sum.textContent = [parts.join(" · ") || (outside ? "" : "Nothing to report."), outside].filter(Boolean).join(" ");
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
  body.replaceChildren(el("p", { class: "hint", text: `Report ${data.report}. The triage only makes a report: nothing was changed. You decide what to do with each picture.` }));
  if (data.groups.length) {
    const shown = data.groups_total > data.groups.length ? ` — the first ${data.groups.length}` : "";
    body.append(el("h3", { class: "tri-h", text: `Duplicates (${data.groups_total} groups)${shown}` }));
    for (const g of data.groups) {
      body.append(el("div", { class: "tri-group" }, ...g.map((i) => thumbCell(i))));
    }
  }
  for (const [cls, title] of Object.entries(TRIAGE_TITLES)) {
    const items = data.items[cls] || [];
    if (!items.length) continue;
    const more = data.counts[cls] > items.length ? ` — the first ${items.length}` : "";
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
