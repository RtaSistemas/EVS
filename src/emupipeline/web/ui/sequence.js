/* ============================================================
   EmuPipeline Control Center — sequence.js
   A sequência dos steps escolhidos (mudar a ordem) e os favoritos.
   Usa $, el, api, toast, announce e state do app.js (só chamados em uso).
   ============================================================ */
"use strict";

const favState = { items: [], current: "" };  // current: nome do favorito carregado

/* ── sequência ──────────────────────────────────────────────────── */

const stepById = (id) => state.steps.find((s) => s.id === id);

/* Na ordem recomendada pelo servidor (StepMeta.place). */
function byPlace(ids) {
  const order = (id) => { const s = stepById(id); return [s.place, s.menu_number]; };
  return ids.filter(stepById).sort((a, b) => order(a)[0] - order(b)[0] || order(a)[1] - order(b)[1]);
}

const sameOrder = (a, b) => a.length === b.length && a.every((id, i) => id === b[i]);
const isRecommended = (ids) => sameOrder(ids, byPlace(ids));

/* Avisos de ordem: os mesmos de core.pipeline.order_warnings. */
function orderWarnings(ids) {
  const found = [];
  ids.forEach((id, i) => {
    const s = stepById(id);
    for (const hint of s.after) {
      if (ids.indexOf(hint.step) > i) {
        const first = stepById(hint.step);
        found.push(`${first.menu_number}. ${first.label} deve vir antes de ${s.menu_number}. ${s.label}: ${hint.why}.`);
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

/* Marcar: entra no lugar recomendado, ou no fim se a ordem já foi mudada à mão. */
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
  announce(`${stepById(id).label}: posição ${to + 1} de ${state.sequence.length}`);
}

/* Move pelo botão e mantém o foco no mesmo step (o botão da ponta fica desligado). */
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
      button("seq-up", "↑", "Subir", i === 0, () => moveByButton(s.id, -1)),
      button("seq-down", "↓", "Descer", i === total - 1, () => moveByButton(s.id, 1)),
      button("seq-remove", "✕", "Tirar", false, () => removeStep(s.id))));
}

function renderSequence() {
  const ids = state.sequence;
  $("#seq-list").replaceChildren(...ids.map((id, i) => seqRow(stepById(id), i, ids.length)));
  $("#seq-empty").classList.toggle("hidden", ids.length > 0);
  $("#btn-seq-reset").classList.toggle("hidden", isRecommended(ids));
  $("#seq-warnings").replaceChildren(...orderWarnings(ids).map((text) => el("li", { text })));
  renderFavorites();
}

/* Arrastar com o mouse; pelo teclado, os botões ↑ e ↓ fazem o mesmo. */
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
    if (from < to) to -= 1;  // ele sai do lugar antes de entrar no outro
    moveStep(dragged, to);
  });
  list.addEventListener("dragend", () => { dragged = null; clear(); });
}

/* ── favoritos ──────────────────────────────────────────────────── */

/* O que um favorito guarda, como está na tela agora. */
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
    el("option", { value: "", text: favState.items.length ? "Escolha um favorito" : "Nenhum favorito salvo" }),
    ...favState.items.map((f) => el("option", { value: f.name, text: f.name })));
  select.value = favState.current;
  select.disabled = state.running || !favState.items.length;
  $("#btn-fav-delete").disabled = state.running || !fav;
  $("#btn-fav-save").disabled = state.running || !state.sequence.length;
  $("#fav-status").textContent = fav && favoriteChanged(fav) ? "Alterado: salve de novo para guardar a mudança." : "";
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
  if (gone.length) toast(`O favorito cita steps que não existem mais: ${gone.join(", ")}.`, true);
  else toast(`Favorito carregado: ${fav.name}.`);
}

function favoriteSummary() {
  const now = currentFavorite("");
  const mode = { "dry-run": "Simular", audit: "Auditar", normal: "Executar" }[now.mode];
  return [
    now.steps.map((id) => stepById(id).label).join(" → "),
    `Modo ${mode}`,
    now.threads ? `${now.threads} arquivo(s) ao mesmo tempo` : "arquivos ao mesmo tempo: o da configuração",
    now.stop_on_error ? "para se um step falhar" : "continua se um step falhar",
    ...(now.reverify ? ["confere de novo os comprimidos"] : []),
  ].join(" · ");
}

function resetFavoriteForm() {
  $("#fav-error").textContent = "";
  $("#btn-fav-ok").textContent = "Salvar";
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
    toast(`Favorito salvo: ${saved.name}.`);
  } catch (err) {
    if (err.status === 409) {
      $("#fav-error").textContent = `${err.message}. Substituir pelo que está na tela?`;
      ok.textContent = "Substituir";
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
  $("#favdel-text").textContent = `Apagar o favorito "${favState.current}"? Nenhum outro arquivo muda.`;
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
  toast(`Favorito apagado: ${name}.`);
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
