/* ============================================================
   EmuPipeline Control Center — sequence.js
   The sequence of the selected steps (to change it) and the favorites.
   Uses $, el, api, toast, announce, and state from app.js (only called in use).
   ============================================================ */
"use strict";

const favState = { items: [], current: "" };  // current: name of the loaded favorite

/* ── sequence ───────────────────────────────────────────────────── */

const stepById = (id) => state.steps.find((s) => s.id === id);

/* In the sequence that the server recommends (StepMeta.place). */
function byPlace(ids) {
  const order = (id) => { const s = stepById(id); return s.place; };
  return ids.filter(stepById).sort((a, b) => order(a) - order(b) || (a < b ? -1 : 1));
}

const sameOrder = (a, b) => a.length === b.length && a.every((id, i) => id === b[i]);
const isRecommended = (ids) => sameOrder(ids, byPlace(ids));

/* Sequence warnings: the same as core.pipeline.order_warnings. */
function orderWarnings(ids) {
  const found = [];
  ids.forEach((id, i) => {
    const s = stepById(id);
    for (const hint of s.after) {
      if (ids.indexOf(hint.step) > i) {
        const first = stepById(hint.step);
        found.push(`“${first.label}” must be before “${s.label}”: ${hint.why}.`);
      }
    }
  });
  return found;
}

function setSequence(ids) {
  state.sequence = ids.filter(stepById);
  const wanted = new Set(state.sequence);
  for (const i of document.querySelectorAll("#step-list input")) i.checked = wanted.has(i.value);
  sequenceChanged();
}

function sequenceChanged() {
  savePrefs();
  renderSequence();
  refreshRunButton();
}

/* Select: the step goes to its recommended position, or to the end if the user changed the sequence. */
function toggleStep(id, on) {
  const rest = state.sequence.filter((s) => s !== id);
  if (!on) state.sequence = rest;
  else state.sequence = isRecommended(rest) ? byPlace([...rest, id]) : [...rest, id];
  sequenceChanged();
}

function moveStep(id, to) {
  const from = state.sequence.indexOf(id);
  if (from < 0 || to < 0 || to >= state.sequence.length || to === from) return;
  state.sequence.splice(from, 1);
  state.sequence.splice(to, 0, id);
  sequenceChanged();
  announce(`${stepById(id).label}: position ${to + 1} of ${state.sequence.length}`);
}

/* Moves with the button and keeps the focus on the same step (at the ends, a button is off). */
function moveByButton(id, delta) {
  moveStep(id, state.sequence.indexOf(id) + delta);
  const row = $(`#seq-list [data-id="${id}"]`);
  const same = row.querySelector(delta < 0 ? ".seq-up" : ".seq-down");
  (same.disabled ? row.querySelector(delta < 0 ? ".seq-down" : ".seq-up") : same).focus();
}

function removeStep(id) {
  const at = state.sequence.indexOf(id);
  setSequence(state.sequence.filter((s) => s !== id));
  const rows = document.querySelectorAll("#seq-list .seq-remove");
  (rows[Math.min(at, rows.length - 1)] || $("#step-list input")).focus();
}

function seqRow(s, i, total) {
  const button = (cls, text, label, disabled, onclick) => el("button", {
    class: `btn-chip ${cls}`, type: "button", "aria-label": `${label} ${s.label}`, title: label,
    disabled: disabled || state.running, onclick }, text);
  return el("li", { class: "seq-item", "data-id": s.id, draggable: state.running ? null : "true" },
    el("span", { class: "seq-grip", "aria-hidden": "true", text: "⠿" }),
    el("span", { class: "seq-pos", text: i + 1 }),
    el("span", { class: "seq-label", text: s.label }),
    el("span", { class: "seq-actions" },
      button("seq-up", "↑", "Move up", i === 0, () => moveByButton(s.id, -1)),
      button("seq-down", "↓", "Move down", i === total - 1, () => moveByButton(s.id, 1)),
      button("seq-remove", "✕", "Remove", false, () => removeStep(s.id))));
}

function renderSequence() {
  const ids = state.sequence;
  $("#seq-list").replaceChildren(...ids.map((id, i) => seqRow(stepById(id), i, ids.length)));
  $("#seq-empty").classList.toggle("hidden", ids.length > 0);
  $("#btn-seq-reset").classList.toggle("hidden", isRecommended(ids));
  $("#seq-warnings").replaceChildren(...orderWarnings(ids).map((text) => el("li", { text })));
  renderFavorites();
}

/* Drag with the mouse; with the keyboard, the buttons ↑ and ↓ do the same. */
function bindDrag() {
  const list = $("#seq-list");
  let dragged = null;
  const clear = () => list.querySelectorAll(".drop-before, .drop-after, .dragging")
    .forEach((n) => n.classList.remove("drop-before", "drop-after", "dragging"));
  const target = (e) => {
    const row = e.target.closest(".seq-item");
    if (!row || !dragged) return null;
    const box = row.getBoundingClientRect();
    return { row, after: e.clientY > box.top + box.height / 2 };
  };
  list.addEventListener("dragstart", (e) => {
    const row = e.target.closest(".seq-item");
    if (!row) return;
    dragged = row.dataset.id;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragged);
    row.classList.add("dragging");
  });
  list.addEventListener("dragover", (e) => {
    const at = target(e);
    if (!at) return;
    e.preventDefault();
    list.querySelectorAll(".drop-before, .drop-after").forEach((n) => n.classList.remove("drop-before", "drop-after"));
    at.row.classList.add(at.after ? "drop-after" : "drop-before");
  });
  list.addEventListener("drop", (e) => {
    const at = target(e);
    if (!at) return;
    e.preventDefault();
    const from = state.sequence.indexOf(dragged);
    let to = state.sequence.indexOf(at.row.dataset.id) + (at.after ? 1 : 0);
    if (from < to) to -= 1;  // it leaves its position before it goes to the other one
    moveStep(dragged, to);
  });
  list.addEventListener("dragend", () => { dragged = null; clear(); });
}

/* ── favorites ──────────────────────────────────────────────────── */

/* What a favorite saves, as it is on the screen now. */
function currentFavorite(name) {
  const p = buildPayload();
  return { name, steps: p.steps, mode: p.mode, threads: p.threads, stop_on_error: p.stop_on_error, reverify: p.reverify };
}

function favoriteChanged(fav) {
  const now = currentFavorite(fav.name);
  return !sameOrder(fav.steps, now.steps)
    || ["mode", "threads", "stop_on_error", "reverify"].some((k) => fav[k] !== now[k]);
}

async function loadFavorites() {
  try { favState.items = (await api("/api/favorites")).favorites; } catch (e) { toast(e.message, true); return; }
  renderFavorites();
}

function renderFavorites() {
  const select = $("#fav-select");
  const fav = favState.items.find((f) => f.name === favState.current);
  if (!fav) favState.current = "";
  select.replaceChildren(
    el("option", { value: "", text: favState.items.length ? "Select a favorite" : "There are no saved favorites" }),
    ...favState.items.map((f) => el("option", { value: f.name, text: f.name })));
  select.value = favState.current;
  select.disabled = state.running || !favState.items.length;
  $("#btn-fav-delete").disabled = state.running || !fav;
  $("#btn-fav-save").disabled = state.running || !state.sequence.length;
  $("#fav-status").textContent = fav && favoriteChanged(fav) ? "Changed: save again to keep the change." : "";
}

function applyFavorite(name) {
  const fav = favState.items.find((f) => f.name === name);
  favState.current = fav ? fav.name : "";
  if (!fav) { savePrefs(); renderFavorites(); return; }
  $(`input[name="mode"][value="${fav.mode}"]`).checked = true;
  $("#opt-threads").value = fav.threads || "";
  $("#opt-errors").value = fav.stop_on_error ? "stop" : "continue";
  $("#opt-reverify").checked = fav.reverify;
  setSequence(fav.steps);
  const gone = fav.steps.filter((id) => !stepById(id));
  if (gone.length) toast(`The favorite has steps that do not exist now: ${gone.join(", ")}.`, true);
  else toast(`Favorite loaded: ${fav.name}.`);
}

function favoriteSummary() {
  const now = currentFavorite("");
  const mode = { "dry-run": "Simulate", audit: "Audit", normal: "Run" }[now.mode];
  return [
    now.steps.map((id) => stepById(id).label).join(" → "),
    `Mode: ${mode}`,
    now.threads ? `${now.threads} file(s) at the same time` : "files at the same time: from the configuration",
    now.stop_on_error ? "stops if a step fails" : "continues if a step fails",
    ...(now.reverify ? ["checks the compressed files again"] : []),
  ].join(" · ");
}

function resetFavoriteForm() {
  $("#fav-error").textContent = "";
  $("#btn-fav-ok").textContent = "Save";
  delete $("#btn-fav-ok").dataset.replace;
}

function openFavorite() {
  rememberOpener("fav");
  resetFavoriteForm();
  $("#fav-name").value = favState.current;
  $("#fav-summary").textContent = favoriteSummary();
  $("#fav-overlay").classList.remove("hidden");
  $("#fav-name").focus();
  $("#fav-name").select();
}

function closeFavorite() {
  $("#fav-overlay").classList.add("hidden");
  restoreFocus("fav");
}

async function saveFavorite(e) {
  e.preventDefault();
  const ok = $("#btn-fav-ok");
  if (ok.disabled) return;
  ok.disabled = true;
  try {
    const body = { ...currentFavorite($("#fav-name").value), replace: ok.dataset.replace === "1" };
    const saved = (await api("/api/favorites", { method: "POST", body })).favorite;
    favState.current = saved.name;
    closeFavorite();
    savePrefs();
    await loadFavorites();
    toast(`Favorite saved: ${saved.name}.`);
  } catch (err) {
    if (err.status === 409) {
      $("#fav-error").textContent = `${err.message}. Replace it with what is on the screen?`;
      ok.textContent = "Replace";
      ok.dataset.replace = "1";
    } else {
      $("#fav-error").textContent = err.message;
      $("#fav-name").focus();
    }
  } finally {
    ok.disabled = false;
  }
}

function openDeleteFavorite() {
  rememberOpener("favdel");
  $("#favdel-text").textContent = `Delete the favorite "${favState.current}"? No other file changes.`;
  $("#favdel-overlay").classList.remove("hidden");
  $("#btn-favdel-cancel").focus();
}

function closeDeleteFavorite() {
  $("#favdel-overlay").classList.add("hidden");
  restoreFocus("favdel");
}

async function deleteFavorite() {
  const name = favState.current;
  try {
    await api("/api/favorites/delete", { method: "POST", body: { name } });
  } catch (e) { toast(e.message, true); }
  favState.current = "";
  closeDeleteFavorite();
  savePrefs();
  await loadFavorites();
  ($("#fav-select").disabled ? $("#btn-fav-save") : $("#fav-select")).focus();
  toast(`Favorite deleted: ${name}.`);
}

function bindSequence() {
  bindDrag();
  $("#btn-seq-reset").addEventListener("click", () => {
    setSequence(byPlace(state.sequence));
    ($("#seq-list button:not(:disabled)") || $("#step-list input")).focus();
  });
  $("#fav-select").addEventListener("change", (e) => applyFavorite(e.target.value));
  $("#btn-fav-save").addEventListener("click", openFavorite);
  $("#btn-fav-delete").addEventListener("click", openDeleteFavorite);
  $("#fav-form").addEventListener("submit", saveFavorite);
  $("#fav-name").addEventListener("input", resetFavoriteForm);
  $("#btn-fav-cancel").addEventListener("click", closeFavorite);
  $("#fav-overlay").addEventListener("click", (e) => { if (e.target.id === "fav-overlay") closeFavorite(); });
  $("#btn-favdel-cancel").addEventListener("click", closeDeleteFavorite);
  $("#btn-favdel-ok").addEventListener("click", deleteFavorite);
  $("#favdel-overlay").addEventListener("click", (e) => { if (e.target.id === "favdel-overlay") closeDeleteFavorite(); });
  $("#opt-reverify").addEventListener("change", renderFavorites);
  $("#opt-threads").addEventListener("input", renderFavorites);
}
