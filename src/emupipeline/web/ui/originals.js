/* ============================================================
   EmuPipeline Control Center — originals.js  (EVS-WO-007 T0)
   Originais guardados em .emupipeline-original: ver, restaurar, apagar.
   Usa $, el, api, toast e fmtSize do app.js (só chamados em uso).
   ============================================================ */
"use strict";

async function loadOriginals() {
  let data;
  try { data = await api("/api/originals"); } catch (e) { toast(e.message, true); return; }
  $("#orig-summary").textContent = data.runs.length
    ? `${data.total_files} arquivo(s) guardado(s) · ${fmtSize(data.total_bytes)} em ${data.runs.length} execução(ões)`
    : "Nada guardado.";
  const list = $("#orig-list");
  list.replaceChildren();
  for (const r of data.runs) {
    list.append(el("li", { class: "orig-row" },
      el("span", { class: "mono", text: r.run_id }),
      el("span", { class: "orig-size", text: `${r.files} arquivo(s) · ${fmtSize(r.bytes)}` }),
      r.missing.length ? el("span", { class: "tag tag-danger", title: r.missing.join("\n"), text: "disco desligado?" }) : null,
      el("button", { type: "button", class: "btn-chip", onclick: () => restoreOriginals(r) }, "Restaurar")));
  }
  if (!data.runs.length) list.append(el("li", { class: "muted", text: "Os arquivos que os steps substituem aparecem aqui." }));
}

function describeRestore(res) {
  const parts = [`${res.restored.length} a restaurar`];
  if (res.removed_outputs && res.removed_outputs.length) parts.push(`${res.removed_outputs.length} saídas da execução guardadas antes (ex.: o .mp4 de um .avi)`);
  if (res.conflicts.length) parts.push(`${res.conflicts.length} já existem no lugar`);
  if (res.changed_outputs && res.changed_outputs.length) parts.push(`${res.changed_outputs.length} saídas mudaram depois da execução (ficam; o original não volta)`);
  if (res.corrupt.length) parts.push(`${res.corrupt.length} com SHA-256 diferente (não voltam)`);
  if (res.permanent.length) parts.push(`${res.permanent.length} apagados de vez`);
  if (res.already.length) parts.push(`${res.already.length} já restaurados`);
  if (res.superseded && res.superseded.length) parts.push(`${res.superseded.length} versões intermediárias (ficam guardadas)`);
  return parts.join(" · ");
}

// Um restaurar/apagar por vez: clique duplo abriria duas confirmações seguidas.
let originalsBusy = false;

/* true se todos os arquivos da execução voltaram. */
async function restoreOriginals(run) {
  if (originalsBusy) return false;
  originalsBusy = true;
  let complete = false;
  try {
    const plan = await api("/api/originals/restore", { method: "POST", body: { run_id: run.run_id, dry_run: true } });
    const changed = (r) => (r.changed_outputs || []).length;
    if (!plan.restored.length && !plan.conflicts.length && !changed(plan)) {
      toast(`Nada a restaurar em ${run.run_id}: ${describeRestore(plan)}.`);
      return false;
    }
    if (!window.confirm(`Restaurar ${run.run_id}?\n${describeRestore(plan)}`)) return false;
    let res = await api("/api/originals/restore", { method: "POST", body: { run_id: run.run_id } });
    const stuck = res.conflicts.length + changed(res);
    if (stuck && window.confirm(
      `${stuck} arquivo(s) já existem no lugar de origem (ou a saída mudou depois da execução).\n` +
      "Trocar pelos originais? O arquivo atual fica guardado antes (dá para desfazer).")) {
      res = await api("/api/originals/restore", { method: "POST", body: { run_id: run.run_id, replace_existing: true } });
    }
    complete = res.restored.length > 0 && !res.conflicts.length && !changed(res) && !res.corrupt.length;
    const removed = (res.removed_outputs || []).length;
    toast(`Restaurado: ${res.restored.length} arquivo(s)` +
      (removed ? `; ${removed} saída(s) da execução guardada(s) nos originais.` : "."));
  } catch (e) { toast(e.message, true); }
  finally { originalsBusy = false; }
  loadOriginals();
  return complete;
}

async function purgeOriginals() {
  const days = parseFloat($("#orig-days").value);
  if (!Number.isFinite(days) || days < 0) { toast("Informe os dias (0 ou mais).", true); return; }
  const everything = days === 0;
  if (originalsBusy) return;
  originalsBusy = true;
  try {
    const plan = await api("/api/originals/purge", { method: "POST", body: { older_than_days: days, dry_run: true, everything } });
    if (!plan.runs.length) { toast(`Nenhuma execução com mais de ${days} dia(s).`); return; }
    const away = [...new Set(plan.runs.flatMap((r) => r.missing))];
    const note = away.length ? `\nNão encontradas (disco desligado?), continuam guardadas: ${away.join(", ")}` : "";
    if (!plan.runs.some((r) => r.folders.length)) { toast(`Nada a apagar.${note}`, true); return; }
    const what = everything ? "TODOS os originais guardados" : `${plan.runs.filter((r) => r.folders.length).length} execução(ões) com mais de ${days} dia(s)`;
    if (!window.confirm(`Apagar de vez ${what}?\nLibera ${fmtSize(plan.freed_bytes)}. Não dá para desfazer.${note}`)) return;
    const res = await api("/api/originals/purge", { method: "POST", body: { older_than_days: days, everything } });
    toast(`Apagado: ${fmtSize(res.freed_bytes)} liberados.`);
  } catch (e) { toast(e.message, true); }
  finally { originalsBusy = false; }
  loadOriginals();
}

function bindOriginals() {
  $("#btn-orig-refresh").addEventListener("click", loadOriginals);
  $("#btn-orig-purge").addEventListener("click", purgeOriginals);
}
