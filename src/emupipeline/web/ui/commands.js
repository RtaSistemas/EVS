/* ============================================================
   EmuPipeline Control Center — commands.js  (EVS-WO-007 T2/T4)
   Upscale benchmark and ROM catalog. The commands are those of the terminal,
   and the server runs them; the output comes with the event "cmd".
   Uses $, el, api, toast, fmtSize, shortPath (app.js) and openPicker (settings.js).
   ============================================================ */
"use strict";

const cmdState = { kind: null, running: false, starting: false, finished: new Set() };

const CMD_TITLE = {
  "upscale-bench": "Upscale benchmark",
  "catalog-scan": "Catalog: scan a folder",
  "catalog-import-dat": "Catalog: import a DAT",
  "dats-fetch": "Download DATs from the internet",
  "archive-pack": "Make a pack of the downloaded files",
};

let datsSources = [];

function field(label, input, help) {
  // The label points to the field (accessible name; a click on the label gives the field the focus).
  const target = input.matches("input, select, textarea") ? input : input.querySelector("input, select, textarea");
  return el("div", { class: "field" }, el("label", { text: label, for: target && target.id ? target.id : null }), input,
    help ? el("div", { class: "cfg-hint", text: help }) : null);
}

// The real state in the server (the page loaded again, or the server started again).
async function syncCommandState() {
  try {
    const data = await api("/api/commands");
    cmdState.running = data.running;
    refreshCommandButton();
  } catch { /* the SSE tries again */ }
}

function openCommand(kind) {
  rememberOpener("cmd");
  // A command is running: the dialog shows it (the log and the form as they are), also if
  // the button is for a different command; a new form would delete its output.
  if ((cmdState.running || cmdState.starting) && cmdState.kind) {
    $("#cmd-overlay").classList.remove("hidden");
    refreshCommandButton();
    $("#btn-cmd-close").focus();
    if (kind !== cmdState.kind) toast(`${CMD_TITLE[cmdState.kind]} is still running.`);
    return;
  }
  cmdState.kind = kind;
  $("#cmd-title").textContent = CMD_TITLE[kind];
  const form = $("#cmd-form");
  form.replaceChildren();
  if (kind === "upscale-bench") {
    form.append(
      el("p", { class: "hint", text: "Makes some pictures of the library smaller, enlarges them again with each model, and compares them with the original. A lower RMSE is nearer to the original. This takes some minutes." }),
      field("Models (empty: all)", el("input", { id: "cmd-models", type: "text", class: "cfg-input mono", placeholder: "realesrgan-x4plus,realesrgan-x4plus-anime" }), "With a comma between them."),
      field("Tile sizes", el("input", { id: "cmd-tiles", type: "text", class: "cfg-input mono", value: "0" }), "0 is automatic; a smaller size uses less GPU memory. Example: 0,128,256."),
      field("Pictures", el("input", { id: "cmd-images", type: "number", class: "cfg-input", min: 1, max: 50, value: 5 })),
      field("Scale", el("select", { id: "cmd-scale", class: "cfg-input" },
        el("option", { value: "", text: "from the configuration" }), ...[2, 3, 4].map((n) => el("option", { value: n, text: `${n}x` })))));
  } else if (kind === "catalog-scan") {
    const path = el("input", { id: "cmd-path", type: "text", class: "cfg-input mono", placeholder: "/run/media/…/Emulation/roms" });
    form.append(
      el("p", { class: "hint", text: "Only reads the ROMs and writes only to the catalog. A new scan skips the files that did not change." }),
      field("Folder of ROMs", el("div", { class: "cfg-path" }, path,
        el("button", { type: "button", class: "btn-chip", "aria-label": "Select a folder", onclick: () => openPicker(["cmd"], path.value, (v) => { path.value = v; }) }, icon("folder")))),
      field("Device", el("input", { id: "cmd-device", type: "text", class: "cfg-input mono", placeholder: "steamdeck" }), "A name that you select: pc, steamdeck, hd-1…"),
      field("System (if the folder is of one system only)", el("input", { id: "cmd-system", type: "text", class: "cfg-input mono", placeholder: "psx" })),
      field("Threads", el("input", { id: "cmd-threads", type: "number", class: "cfg-input", min: 1, max: 16, value: 1 }), "Use 4 or more on an SSD."),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-full", type: "checkbox" }), " Full hash also for large files (slow)"),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-rescan", type: "checkbox" }), " Read all the files again, also those with no change"),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-dry", type: "checkbox" }), " Only count the files (do not read them)"));
  } else if (kind === "dats-fetch") {
    const source = el("select", { id: "cmd-source", class: "cfg-input" },
      ...datsSources.map((x) => el("option", { value: x.id, text: `${x.label} (${x.id})` })));
    form.append(
      el("p", { class: "hint", text: "Downloads the DAT, checks that it is a real DAT, and keeps it. The old version is never deleted. For libretro, give the name of the file or a part of it." }),
      field("Source", source),
      field("Names of the files (one on each line; empty: the default of the source)", el("textarea", { id: "cmd-names", class: "cfg-input mono", rows: 3, placeholder: "Nintendo - Super Nintendo Entertainment System.dat" })),
      field("Or all the names that contain…", el("input", { id: "cmd-match", type: "text", class: "cfg-input mono", placeholder: "Sony" }), "A maximum of 25 files."));
  } else if (kind === "archive-pack") {
    form.append(
      el("p", { class: "hint", text: "Puts the downloaded tools and DATs in one folder, with MANIFEST.json (the source of each file), SHA256SUMS, and a README, and checks all of them. Nothing is sent to the internet. The pack gives no license; each file keeps the license of its authors." }),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-dry", type: "checkbox", checked: true }), " Only show what the pack would contain (write nothing)"));
  } else {
    const dats = el("textarea", { id: "cmd-dats", class: "cfg-input mono", rows: 3, placeholder: "/home/player/dats/Nintendo - SNES.dat" });
    form.append(
      el("p", { class: "hint", text: "Without a DAT, nothing is identified. No-Intro, Redump, MAME, and FBNeo are accepted." }),
      field("DAT files (one path on each line)", el("div", { class: "cfg-path" }, dats,
        el("button", { type: "button", class: "btn-chip", "aria-label": "Select a DAT file", title: "Adds the selected file",
          onclick: () => openPicker(["cmd"], "", (v) => { dats.value = (dats.value.trim() ? `${dats.value.trim()}\n` : "") + v; }, "file") }, icon("file")))));
  }
  cmdPending.length = 0;
  $("#cmd-log").textContent = "";
  $("#cmd-overlay").classList.remove("hidden");
  refreshCommandButton();
  $("#btn-cmd-close").focus();
}

function closeCommand() {
  $("#cmd-overlay").classList.add("hidden");
  restoreFocus("cmd");
}

function refreshCommandButton() {
  const busy = cmdState.running || cmdState.starting;
  $("#btn-cmd-run").disabled = busy;
  $("#btn-cmd-run").textContent = busy ? "Running…" : "Run";
  $("#btn-cmd-cancel").classList.toggle("hidden", !cmdState.running);
  refreshRunButton();  // the run of steps waits for the end of the command
}

async function cancelCommand() {
  $("#btn-cmd-cancel").disabled = true;
  try {
    const r = await api("/api/cancel", { method: "POST" });
    if (!r.cancelled) toast("Nothing is in progress.");
  } catch (e) { toast(e.message, true); }
  finally { $("#btn-cmd-cancel").disabled = false; }
}

// Output of the command: a maximum of CMD_LOG_MAX characters (a long scan does not
// grow without an end) and one write for each screen frame, not one for each line.
const CMD_LOG_MAX = 200000;
const cmdPending = [];
let cmdFlush = 0;

function writeCmdLog(text) {
  cmdPending.push(text);
  if (cmdFlush) return;
  cmdFlush = requestAnimationFrame(() => {
    cmdFlush = 0;
    const log = $("#cmd-log");
    let all = log.textContent + cmdPending.splice(0).join("");
    if (all.length > CMD_LOG_MAX) all = "…\n" + all.slice(all.length - CMD_LOG_MAX);
    log.textContent = all;
    log.scrollTop = log.scrollHeight;
  });
}

function commandBody() {
  const v = (id) => $(`#${id}`).value.trim();
  if (cmdState.kind === "upscale-bench") {
    const list = (id) => v(id).split(",").map((x) => x.trim()).filter(Boolean);
    const body = { models: list("cmd-models"), tiles: list("cmd-tiles").map(Number), images: parseInt(v("cmd-images"), 10) };
    if (v("cmd-scale")) body.scale = parseInt(v("cmd-scale"), 10);
    return ["/api/bench", body];
  }
  if (cmdState.kind === "catalog-scan") {
    return ["/api/catalog/scan", {
      path: v("cmd-path"), device: v("cmd-device"), system: v("cmd-system") || null,
      threads: parseInt(v("cmd-threads"), 10) || null, full: $("#cmd-full").checked,
      rescan: $("#cmd-rescan").checked, dry_run: $("#cmd-dry").checked,
    }];
  }
  if (cmdState.kind === "dats-fetch") {
    return ["/api/dats/fetch", {
      source: v("cmd-source"), match: v("cmd-match") || null,
      names: v("cmd-names").split("\n").map((x) => x.trim()).filter(Boolean),
    }];
  }
  if (cmdState.kind === "archive-pack") return ["/api/archive/pack", { dry_run: $("#cmd-dry").checked }];
  return ["/api/catalog/import-dat", { files: v("cmd-dats").split("\n").map((x) => x.trim()).filter(Boolean) }];
}

async function runCommand() {
  if (cmdState.running || cmdState.starting) return;  // double click: one command only
  const [url, body] = commandBody();
  cmdState.starting = true;
  refreshCommandButton();
  cmdPending.length = 0;
  $("#cmd-log").textContent = "";
  try {
    const r = await api(url, { method: "POST", body });
    // The SSE possibly gave the end of the command before this answer.
    cmdState.running = !cmdState.finished.has(r.job.id);
  } catch (e) { toast(e.message, true); }
  finally {
    cmdState.starting = false;
    refreshCommandButton();
  }
}

function applyCmdEvent(ev) {
  writeCmdLog(`${ev.line}\n`);
}

function applyCmdJob(job) {
  cmdState.running = job.status === "running";
  if (!cmdState.running) cmdState.finished.add(job.id);
  refreshCommandButton();
  if (job.status === "running") return;
  const ok = job.status === "done";
  writeCmdLog(ok ? "\n✓ Completed.\n"
    : job.status === "cancelled" ? "\n■ Cancelled.\n"
    : `\n✗ Stopped with an error (code ${job.returncode}).\n`);
  if (ok) { loadCatalog(); loadDats(); }
}

/* ── catalog summary ────────────────────────────────────────────── */

async function loadCatalog() {
  let data;
  try { data = await api("/api/catalog"); } catch (e) { $("#cat-summary").textContent = e.message; return; }
  const summary = $("#cat-summary");
  if (!data.exists) { summary.textContent = "There is no catalog yet. Import a DAT and scan a folder."; $("#cat-table").replaceChildren(); return; }
  const units = data.systems.reduce((n, s) => n + s.units, 0);
  const known = data.systems.reduce((n, s) => n + s.identified, 0);
  summary.textContent = `${data.volumes.length} volume(s) · ${data.dats.length} DAT(s) · ${units ? Math.round(100 * known / units) : 0}% identified`;
  const partial = data.volumes.filter((v) => v.last_status !== "done").map((v) => v.device);
  if (partial.length) summary.textContent += ` · ⚠ the last scan is not complete: ${partial.join(", ")}`;
  const rows = data.systems.map((s) => el("tr", {},
    el("td", { text: s.device }), el("td", { text: s.system }),
    el("td", { class: "num", text: s.files }), el("td", { class: "num", text: fmtSize(s.bytes) }),
    el("td", { class: "num", text: s.units ? `${Math.round(100 * s.identified / s.units)}%` : "—" }),
    el("td", { class: "num", text: s.quick_only || "" }),
    el("td", { class: "num", text: s.errors || "" })));
  $("#cat-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Device", "System", "Files", "Size", "Identif.", "Quick only", "Errors"].map((h) => el("th", { text: h, title: h === "Quick only" ? "Large files, read only at the start and at the end: they do not agree with a DAT" : null })))),
    el("tbody", {}, ...rows));
}

/* ── downloaded DATs ────────────────────────────────────────────── */

async function loadDats() {
  let data;
  try { data = await api("/api/dats"); } catch (e) { $("#dats-summary").textContent = e.message; return; }
  datsSources = data.sources;
  const bad = data.downloaded.filter((d) => d.state !== "ok").length;
  $("#dats-summary").textContent = data.downloaded.length
    ? `${data.downloaded.length} DAT(s) in ${shortPath(data.root)}${bad ? ` · ${bad} with a problem` : ""}${data.downloaded.filter((d) => d.detail).map((d) => ` · ${d.detail}`).join("")}`
    : `There are no downloaded DATs. Folder: ${shortPath(data.root)}`;
  const rows = data.downloaded.map((d) => el("tr", {},
    el("td", { text: d.source }), el("td", { text: d.name }), el("td", { text: d.dat_version }),
    el("td", { class: "num", text: d.games }), el("td", { text: d.fetched_at.slice(0, 10) }),
    el("td", { text: d.state === "ok" ? "ok" : `⚠ ${d.state}`, title: d.detail || "" })));
  $("#dats-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Source", "File", "Version", "Games", "Downloaded", "Status"].map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows));
}

function bindCommands() {
  $("#btn-dats-fetch").addEventListener("click", () => openCommand("dats-fetch"));
  $("#btn-dats-pack").addEventListener("click", () => openCommand("archive-pack"));
  $("#btn-dats-refresh").addEventListener("click", loadDats);
  $("#btn-bench-open").addEventListener("click", () => openCommand("upscale-bench"));
  $("#btn-cat-scan").addEventListener("click", () => openCommand("catalog-scan"));
  $("#btn-cat-dat").addEventListener("click", () => openCommand("catalog-import-dat"));
  $("#btn-cat-refresh").addEventListener("click", loadCatalog);
  $("#btn-cmd-close").addEventListener("click", closeCommand);
  $("#btn-cmd-run").addEventListener("click", runCommand);
  $("#btn-cmd-cancel").addEventListener("click", cancelCommand);
}
