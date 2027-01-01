/* ============================================================
   EmuPipeline Control Center — originals.js  (EVS-WO-007 T0)
   Files kept in .emupipeline-original: list, restore, delete.
   Uses $, el, api, toast, and fmtSize from app.js (only called in use).
   ============================================================ */
"use strict";

async function loadOriginals() {
  let data;
  try { data = await api("/api/originals"); } catch (e) { toast(e.message, true); return; }
  $("#orig-summary").textContent = data.runs.length
    ? `${data.total_files} kept file(s) · ${fmtSize(data.total_bytes)} in ${data.runs.length} run(s)`
    : "There are no kept files.";
  const list = $("#orig-list");
  list.replaceChildren();
  for (const r of data.runs) {
    list.append(el("li", { class: "orig-row" },
      el("span", { class: "mono", text: r.run_id }),
      el("span", { class: "orig-size", text: `${r.files} file(s) · ${fmtSize(r.bytes)}` }),
      r.missing.length ? el("span", { class: "tag tag-danger", title: r.missing.join("\n"), text: "is the disk off?" }) : null,
      el("button", { type: "button", class: "btn-chip", onclick: () => restoreOriginals(r) }, "Restore")));
  }
  if (!data.runs.length) list.append(el("li", { class: "muted", text: "The files that the steps replace show here." }));
}

function describeRestore(res) {
  const parts = [`${res.restored.length} to restore`];
  if (res.removed_outputs && res.removed_outputs.length) parts.push(`${res.removed_outputs.length} output(s) of the run kept first (example: the .mp4 of an .avi)`);
  if (res.conflicts.length) parts.push(`${res.conflicts.length} already at the location`);
  if (res.changed_outputs && res.changed_outputs.length) parts.push(`${res.changed_outputs.length} output(s) changed after the run (they stay; the original is not restored)`);
  if (res.corrupt.length) parts.push(`${res.corrupt.length} with a different SHA-256 (not restored)`);
  if (res.permanent.length) parts.push(`${res.permanent.length} permanently deleted`);
  if (res.already.length) parts.push(`${res.already.length} restored before`);
  if (res.superseded && res.superseded.length) parts.push(`${res.superseded.length} intermediate version(s) (they stay as kept files)`);
  return parts.join(" · ");
}

// One restore/deletion at a time: a double click would open two confirmations.
let originalsBusy = false;

/* true if all the files of the run are back. */
async function restoreOriginals(run) {
  if (originalsBusy) return false;
  originalsBusy = true;
  let complete = false;
  try {
    const plan = await api("/api/originals/restore", { method: "POST", body: { run_id: run.run_id, dry_run: true } });
    const changed = (r) => (r.changed_outputs || []).length;
    if (!plan.restored.length && !plan.conflicts.length && !changed(plan)) {
      toast(`Nothing to restore in ${run.run_id}: ${describeRestore(plan)}.`);
      return false;
    }
    if (!window.confirm(`Restore ${run.run_id}?\n${describeRestore(plan)}`)) return false;
    let res = await api("/api/originals/restore", { method: "POST", body: { run_id: run.run_id } });
    const stuck = res.conflicts.length + changed(res);
    if (stuck && window.confirm(
      `${stuck} file(s) exist at the original location (or the output changed after the run).\n` +
      "Replace them with the originals? The current file is kept first (you can undo this).")) {
      res = await api("/api/originals/restore", { method: "POST", body: { run_id: run.run_id, replace_existing: true } });
    }
    complete = res.restored.length > 0 && !res.conflicts.length && !changed(res) && !res.corrupt.length;
    const removed = (res.removed_outputs || []).length;
    toast(`Restored: ${res.restored.length} file(s)` +
      (removed ? `; ${removed} output(s) of the run moved to the kept files.` : "."));
  } catch (e) { toast(e.message, true); }
  finally { originalsBusy = false; }
  loadOriginals();
  return complete;
}

async function purgeOriginals() {
  const days = parseFloat($("#orig-days").value);
  if (!Number.isFinite(days) || days < 0) { toast("Give the number of days (0 or more).", true); return; }
  const everything = days === 0;
  if (originalsBusy) return;
  originalsBusy = true;
  try {
    const plan = await api("/api/originals/purge", { method: "POST", body: { older_than_days: days, dry_run: true, everything } });
    if (!plan.runs.length) { toast(`There are no runs older than ${days} day(s).`); return; }
    const away = [...new Set(plan.runs.flatMap((r) => r.missing))];
    const note = away.length ? `\nNot found (is the disk off?), they stay as kept files: ${away.join(", ")}` : "";
    if (!plan.runs.some((r) => r.folders.length)) { toast(`Nothing to delete.${note}`, true); return; }
    const what = everything ? "ALL the kept files" : `${plan.runs.filter((r) => r.folders.length).length} run(s) older than ${days} day(s)`;
    if (!window.confirm(`Permanently delete ${what}?\nThis makes ${fmtSize(plan.freed_bytes)} free. You cannot undo it.${note}`)) return;
    const res = await api("/api/originals/purge", { method: "POST", body: { older_than_days: days, everything } });
    toast(`Deleted: ${fmtSize(res.freed_bytes)} made free.`);
  } catch (e) { toast(e.message, true); }
  finally { originalsBusy = false; }
  loadOriginals();
}

function bindOriginals() {
  $("#btn-orig-refresh").addEventListener("click", loadOriginals);
  $("#btn-orig-purge").addEventListener("click", purgeOriginals);
}
