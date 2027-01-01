/* ============================================================
   EmuPipeline Control Center — settings.js  (EVS-WO-006)
   Settings screen, made from the schema (pydantic → JSON Schema).
   Uses $, el, api, and toast from app.js (loaded later; only called in use).
   ============================================================ */
"use strict";

/* "Start here": the fields that almost all users need; the others have a good default. */
const ESSENTIALS = "(essential)";
const ESSENTIAL_FIELDS = ["global.base_dir", "paths.images", "paths.input_roms", "paths.videos", "paths.dat_file"];

const cfgState = {
  schema: null,      // JSON Schema of the configuration
  saved: {},         // values saved in the current version
  values: {},        // the copy that the user changes
  effective: null,   // the values in use (with defaults); null without a configuration
  revision: null,    // the version that was read (null: nothing saved)
  errors: {},        // field → message (from the last refused save)
  drafts: {},        // JSON field → typed text that is not valid JSON yet
  shown: new Set(),  // errors that the current drawing showed next to a field or a group
  restoring: false,  // a restore is in progress (a double click saves one version only)
  section: null,     // the section on the screen
  view: "edit",      // edit | history
  picker: null,      // { input, path } of the open folder picker
};

/* ── schema utilities ──────────────────────────────────────────── */

function cfgResolve(spec) {
  if (spec && spec.$ref) return cfgState.schema.$defs[spec.$ref.split("/").pop()];
  return spec || {};
}

/* {anyOf: [X, {type: null}]} → [X, true] */
function cfgUnwrap(spec) {
  const s = cfgResolve(spec);
  if (Array.isArray(s.anyOf)) {
    const real = s.anyOf.filter((x) => x.type !== "null");
    if (real.length === 1) {
      return [{ ...cfgResolve(real[0]), description: s.description, default: s.default, kind: s.kind, label: s.label }, true];
    }
  }
  return [s, false];
}

function cfgChoices(spec) {
  if (Array.isArray(spec.enum)) return spec.enum;
  const m = /^\^\(([\w|-]+)\)\$$/.exec(spec.pattern || "");
  return m ? m[1].split("|") : null;
}

function cfgGet(obj, path) {
  let cur = obj;
  for (const part of path) {
    if (cur === null || typeof cur !== "object" || !(part in cur)) return undefined;
    cur = cur[part];
  }
  return cur;
}

function cfgSet(obj, path, value) {
  let cur = obj;
  for (const part of path.slice(0, -1)) {
    if (cur[part] === null || typeof cur[part] !== "object") cur[part] = {};
    cur = cur[part];
  }
  if (value === undefined) delete cur[path[path.length - 1]];
  else cur[path[path.length - 1]] = value;
}

function cfgDefault(spec, path) {
  const eff = cfgState.effective ? cfgGet(cfgState.effective, path) : undefined;
  return eff !== undefined ? eff : spec.default;
}

/* Short title of a section: the first sentence of its description. */
function cfgTitle(description, key) {
  return (description || key).split(/[.:] /)[0].replace(/[.:]$/, "");
}

function cfgShow(value) {
  if (value === undefined || value === null || value === "") return "empty";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/* The section of a field with an error, or null ("(config)", unknown name). */
function cfgSectionOf(field) {
  const key = String(field).split(".")[0];
  return Object.prototype.hasOwnProperty.call(cfgState.schema.properties, key) ? key : null;
}

/* Applies to the new version (fresh) only what the user changed from the version
   where the changes started (base): what a different tab saved stays. */
function cfgRebase(base, edited, fresh) {
  const a = flatten(base);
  const b = flatten(edited);
  const out = structuredClone(fresh);
  for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
    if (JSON.stringify(a[k]) !== JSON.stringify(b[k])) cfgSet(out, k.split("."), b[k]);
  }
  return out;
}

/* ── open, read, save ───────────────────────────────────────────── */

async function openSettings(section = null) {
  rememberOpener("settings");
  $("#settings-overlay").classList.remove("hidden");
  $("#settings-where").textContent = "Loading…";  // the version on the screen is the one of this opening
  await loadSettings();
  if (section) cfgState.section = section;
  cfgState.view = "edit";
  renderSettings();
  $("#btn-settings-close").focus();
}

function closeSettings() {
  if (cfgDirty() && !window.confirm("Discard the changes that are not saved?")) return;
  $("#settings-overlay").classList.add("hidden");
  closePicker();
  restoreFocus("settings");
}

async function loadSettings() {
  applySettings(await api("/api/settings"));
}

function applySettings(data) {
  cfgState.schema = data.schema;
  cfgState.saved = data.values || {};
  cfgState.values = structuredClone(cfgState.saved);
  cfgState.effective = data.effective;
  cfgState.revision = data.revision;
  cfgState.errors = {};
  cfgState.drafts = {};
  for (const e of data.error || []) cfgState.errors[e.field] = e.message;
  if (cfgState.section !== ESSENTIALS && !cfgSectionOf(cfgState.section)) cfgState.section = ESSENTIALS;
  $("#settings-where").textContent = data.revision
    ? `Version ${data.revision} · saved ${fmtStamp(data.saved_at)} (${data.source}) · ${data.settings_path}`
    : `Nothing saved yet · ${data.settings_path}`;
}

function fmtStamp(iso) {
  try { return new Date(iso).toLocaleString("en-GB"); } catch { return iso; }
}

function cfgDirty() {
  return Object.keys(cfgState.drafts).length > 0
    || JSON.stringify(cfgState.values) !== JSON.stringify(cfgState.saved);
}

async function saveSettings() {
  const pending = Object.keys(cfgState.drafts);
  if (pending.length) {  // a save without the draft would lose the typed text
    const section = cfgSectionOf(pending[0]);
    if (section) { cfgState.view = "edit"; cfgState.section = section; renderSettings(); }
    toast(`Correct the JSON of ${pending.join(", ")} before you save.`, true);
    return;
  }
  const btn = $("#btn-settings-save");
  btn.disabled = true;
  const firstTime = cfgState.revision === null;
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ values: cfgState.values, expected: cfgState.revision || 0 }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 422) {
      cfgState.errors = {};
      for (const e of data.errors || []) cfgState.errors[e.field] = e.message;
      // Go to the section of the first error that has one; the others go to the banner.
      const first = Object.keys(cfgState.errors).map(cfgSectionOf).find(Boolean);
      const here = cfgState.section === ESSENTIALS
        && Object.keys(cfgState.errors).every((f) => ESSENTIAL_FIELDS.includes(f));
      if (first && !here) { cfgState.view = "edit"; cfgState.section = first; }
      renderSettings();
      toast(`Nothing was saved: ${Object.keys(cfgState.errors).length} field(s) refused.`, true);
      return;
    }
    if (res.status === 409) {
      await rebaseAfterConflict();
      return;
    }
    if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
    toast(data.applied === "next_run"
      ? `Version ${data.revision} is saved. It applies from the next run.`
      : `Version ${data.revision} is saved.`);
    await afterNewVersion();
    if (firstTime) closeSettings();  // configured: the main screen is next
  } catch (e) {
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
}

/* 409: a different tab (or the terminal) saved first. Read again and apply the changes of
   the user to the new version; the user examines them and saves again. */
async function rebaseAfterConflict() {
  const base = cfgState.saved;
  const edited = cfgState.values;
  const drafts = cfgState.drafts;
  applySettings(await api("/api/settings"));
  cfgState.values = cfgRebase(base, edited, cfgState.saved);
  cfgState.drafts = drafts;
  renderSettings();
  toast(`A different window saved version ${cfgState.revision} during your changes. `
    + "Your changes are still here, on top of it: examine them and save again.", true);
}

/* The other parts of the panel read the new configuration (folders, tools, preview). */
async function afterNewVersion() {
  await loadSettings();
  renderSettings();
  await loadInfo();
  // All that needs the configuration: warnings of the steps ("changes files"), missing
  // tools, and the cards (without a configuration they stayed in "Loading…").
  for (const load of [loadSteps, loadReports, loadEnv, loadPreviewLists, loadOriginals, loadCatalog, loadDats, loadTriage]) {
    Promise.resolve().then(load).catch((e) => toast(e.message, true));
  }
}

/* ── drawing ────────────────────────────────────────────────────── */

function renderSettings() {
  const nav = $("#settings-nav");
  nav.replaceChildren();
  const props = cfgState.schema.properties;
  nav.append(el("button", {
    type: "button",
    class: `nav-item${cfgState.view === "edit" && cfgState.section === ESSENTIALS ? " active" : ""}`,
    onclick: () => { cfgState.view = "edit"; cfgState.section = ESSENTIALS; renderSettings(); },
  }, "Start here"));
  for (const [key, spec] of Object.entries(props)) {
    const bad = Object.keys(cfgState.errors).some((f) => f === key || f.startsWith(`${key}.`));
    nav.append(el("button", {
      type: "button",
      class: `nav-item${cfgState.view === "edit" && cfgState.section === key ? " active" : ""}${bad ? " bad" : ""}`,
      onclick: () => { cfgState.view = "edit"; cfgState.section = key; renderSettings(); },
    }, cfgTitle(spec.description, key)));
  }
  nav.append(el("button", {
    type: "button", class: `nav-item nav-history${cfgState.view === "history" ? " active" : ""}`,
    onclick: () => { cfgState.view = "history"; renderSettings(); },
  }, "History"));

  const body = $("#settings-body");
  body.replaceChildren();
  cfgState.shown = new Set();
  if (cfgState.view === "history") {
    renderHistory(body);
  } else if (cfgState.section === ESSENTIALS) {
    renderEssentials(body);
  } else {
    const [spec] = cfgUnwrap(props[cfgState.section]);
    if (spec.properties) {
      if (spec.description) body.append(el("p", { class: "cfg-intro", text: spec.description }));
      body.append(renderGroup(spec, [cfgState.section]));
    } else {  // a section that is a map (tools): one field only
      body.append(el("div", { class: "cfg-group" }, renderField(props[cfgState.section], [cfgState.section], false)));
    }
  }
  const banner = renderBanner();
  if (banner) body.prepend(banner);
  const dirty = cfgDirty();
  $("#btn-settings-save").disabled = !dirty && cfgState.revision !== null;
  $("#btn-settings-discard").disabled = !dirty;
  $("#settings-dirty").classList.toggle("hidden", !dirty);
}

function renderEssentials(body) {
  body.append(el("p", { class: "cfg-intro", text:
    "Select the base folder and tell where your files are. Fill in only what you use: "
    + "a step without its folder is not selected, and the other settings have a default." }));
  const box = el("div", { class: "cfg-group" });
  for (const dotted of ESSENTIAL_FIELDS) {
    const path = dotted.split(".");
    const [section] = cfgUnwrap(cfgState.schema.properties[path[0]]);
    box.append(renderField(section.properties[path[1]], path, false));
  }
  body.append(box);
}

/* Errors that no field on the screen shows: without a section ("(config)", unknown name)
   or of the open section without a field. Those of the other sections show in the menu. */
function renderBanner() {
  const loose = Object.entries(cfgState.errors).filter(([field]) => {
    const section = cfgSectionOf(field);
    if (section === null) return true;
    return cfgState.view === "edit" && section === cfgState.section && !cfgState.shown.has(field);
  });
  if (!loose.length) return null;
  return el("div", { class: "cfg-banner", role: "alert" },
    el("b", { text: "Nothing was saved:" }),
    el("ul", {}, ...loose.map(([field, message]) =>
      el("li", { text: field === "(config)" ? message : `${field}: ${message}` }))));
}

/* Errors of a path: its error and, if requested, those in it (path + "."). */
function errorsAt(dotted, nested) {
  const found = Object.entries(cfgState.errors).filter(([field]) =>
    field === dotted || (nested && field.startsWith(`${dotted}.`)));
  for (const [field] of found) cfgState.shown.add(field);
  return found;
}

function errorLines(found, dotted) {
  return found.map(([field, message]) => el("div", { class: "cfg-error", role: "alert",
    text: field === dotted ? message : `${field.slice(dotted.length + 1)}: ${message}` }));
}

function renderGroup(spec, path) {
  const box = el("div", { class: "cfg-group" });
  const dotted = path.join(".");
  box.append(...errorLines(errorsAt(dotted, false), dotted));  // error of the full group
  const required = new Set(spec.required || []);
  for (const [key, child] of Object.entries(spec.properties || {})) {
    const [inner] = cfgUnwrap(child);
    if (inner.properties) {
      box.append(el("fieldset", { class: "cfg-sub" },
        el("legend", { text: inner.description || key }),
        renderGroup(inner, [...path, key])));
    } else {
      box.append(renderField(child, [...path, key], required.has(key)));
    }
  }
  return box;
}

function renderField(rawSpec, path, required) {
  const [spec, nullable] = cfgUnwrap(rawSpec);
  const id = `cfg-${path.join("-")}`;
  const dotted = path.join(".");
  const stored = cfgGet(cfgState.values, path);
  const fallback = cfgDefault(spec, path);
  const found = errorsAt(dotted, true);  // of the field and those in it (tools.<id>.path)
  const error = found.length > 0;
  const draft = Object.prototype.hasOwnProperty.call(cfgState.drafts, dotted);
  const control = renderControl(spec, path, id, stored, fallback, nullable);
  const reset = (stored !== undefined || draft) && !required
    ? el("button", { type: "button", class: "btn-chip", title: "Go back to the default",
                     "aria-label": `Set ${dotted} to the default`,
                     onclick: () => {
                       cfgSet(cfgState.values, path, undefined);
                       delete cfgState.drafts[dotted];
                       renderSettings();
                     } }, "↺")
    : null;
  const label = rawSpec.label || spec.label || path[path.length - 1];
  return el("div", { class: `cfg-field${error ? " has-error" : ""}${stored !== undefined ? " is-set" : ""}` },
    el("div", { class: "cfg-head" },
      el("label", { for: id, class: "cfg-label", text: required ? `${label} *` : label }),
      reset),
    control,
    el("div", { class: "cfg-key", text: dotted }),
    rawSpec.description || spec.description
      ? el("div", { class: "cfg-help", text: rawSpec.description || spec.description }) : null,
    el("div", { class: "cfg-default", text: stored === undefined
      ? (required ? "required" : `default: ${cfgShow(fallback)}`)
      : `default: ${cfgShow(spec.default)}` }),
    ...errorLines(found, dotted));
}

function isPathSpec(spec) {
  return spec.format === "path";
}

// Draw again after the focus moved to the next field (Tab, click), then give it back to
// that field: a drawing in "change" replaced the field, and the focus went to the page top.
const FOCUSABLE = "#settings-body input, #settings-body select, #settings-body textarea, #settings-body button";

function renderKeepingFocus() {
  setTimeout(() => {
    // The position of the focus in the controls (the button of the picker has no ID).
    const at = [...document.querySelectorAll(FOCUSABLE)].indexOf(document.activeElement);
    renderSettings();
    const again = at >= 0 ? document.querySelectorAll(FOCUSABLE)[at] : null;
    if (again) again.focus();
  }, 0);
}

function renderControl(spec, path, id, stored, fallback, nullable) {
  const dotted = path.join(".");
  const set = (value) => {
    cfgSet(cfgState.values, path, value);
    delete cfgState.errors[dotted];
    delete cfgState.drafts[dotted];
    renderKeepingFocus();
  };
  const choices = cfgChoices(spec);

  if (spec.type === "boolean") {
    const box = el("input", { id, type: "checkbox", class: "cfg-switch" });
    box.checked = stored !== undefined ? Boolean(stored) : Boolean(fallback);
    box.addEventListener("change", () => set(box.checked));
    return el("label", { class: "checkbox-label" }, box, box.checked ? "on" : "off");
  }
  if (choices) {
    const sel = el("select", { id, class: "cfg-input" },
      ...(nullable ? [el("option", { value: "", text: "(empty)" })] : []),
      ...choices.map((c) => el("option", { value: c, text: c })));
    sel.value = stored !== undefined ? (stored ?? "") : (fallback ?? "");
    sel.addEventListener("change", () => set(sel.value === "" ? null : sel.value));
    return sel;
  }
  if (spec.type === "integer" || spec.type === "number") {
    const input = el("input", {
      id, type: "number", class: "cfg-input",
      min: spec.minimum ?? spec.exclusiveMinimum, max: spec.maximum ?? spec.exclusiveMaximum,
      step: spec.type === "integer" ? 1 : "any", placeholder: cfgShow(fallback),
    });
    if (stored !== undefined && stored !== null) input.value = stored;
    input.addEventListener("change", () => {
      if (input.value === "") set(nullable && stored !== undefined ? null : undefined);
      else set(spec.type === "integer" ? parseInt(input.value, 10) : parseFloat(input.value));
    });
    return input;
  }
  if (spec.type === "array" && cfgResolve(spec.items).type === "string") {
    const area = el("textarea", { id, class: "cfg-input cfg-list", rows: 3,
                                  placeholder: (fallback || []).join("\n") });
    if (Array.isArray(stored)) area.value = stored.join("\n");
    area.addEventListener("change", () => {
      const items = area.value.split("\n").map((x) => x.trim()).filter(Boolean);
      set(area.value.trim() === "" ? undefined : items);
    });
    return el("div", {}, area, el("div", { class: "cfg-hint", text: "One item on each line." }));
  }
  if (spec.type === "object" || spec.type === "array") {
    const area = el("textarea", { id, class: "cfg-input cfg-json mono", rows: 4,
                                  placeholder: JSON.stringify(fallback ?? {}, null, 1) });
    // The draft that is not valid JSON yet stays on the screen after each drawing.
    if (Object.prototype.hasOwnProperty.call(cfgState.drafts, dotted)) area.value = cfgState.drafts[dotted];
    else if (stored !== undefined) area.value = JSON.stringify(stored, null, 1);
    area.addEventListener("change", () => {
      if (area.value.trim() === "") { set(undefined); return; }
      let parsed;
      try { parsed = JSON.parse(area.value); } catch {
        cfgState.drafts[dotted] = area.value;
        cfgState.errors[dotted] = "this JSON is not valid";
        renderKeepingFocus();
        return;
      }
      set(parsed);
    });
    return el("div", {}, area, el("div", { class: "cfg-hint", text: "In JSON." }));
  }
  const input = el("input", { id, type: "text", class: "cfg-input mono", placeholder: cfgShow(fallback),
                              spellcheck: "false" });
  if (stored !== undefined && stored !== null) input.value = stored;
  input.addEventListener("change", () => {
    const v = input.value.trim();
    set(v === "" ? (nullable && stored !== undefined ? null : undefined) : v);
  });
  if (!isPathSpec(spec)) return input;
  const kind = spec.kind === "file" ? "file" : "dir";
  const noun = kind === "file" ? "file" : "folder";
  return el("div", { class: "cfg-path" }, input,
    el("button", { type: "button", class: "btn-chip", title: `Select a ${noun}`,
                   "aria-label": `Select a ${noun} for ${path.join(".")}`,
                   onclick: () => openPicker(path, input.value || (typeof fallback === "string" ? fallback : ""), null, kind) },
       icon(kind === "file" ? "file" : "folder")));
}

/* ── history ────────────────────────────────────────────────────── */

function flatten(obj, prefix = "", out = {}) {
  for (const [k, v] of Object.entries(obj || {})) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) flatten(v, key, out);
    else out[key] = v;
  }
  return out;
}

async function renderHistory(body) {
  body.append(el("p", { class: "cfg-intro",
    text: "Each save makes a version. A restore saves the old values as a new version." }));
  const list = el("ol", { class: "cfg-history" });
  body.append(list);
  let data;
  try { data = await api("/api/settings/history"); } catch (e) { toast(e.message, true); return; }
  if (!data.revisions.length) list.append(el("li", { class: "muted", text: "There are no saved versions." }));
  for (const r of data.revisions) {
    const changes = el("div", { class: "cfg-changes hidden" });
    const current = r.revision === cfgState.revision;
    const item = el("li", { class: "cfg-rev" },
      el("div", { class: "cfg-rev-head" },
        el("span", { class: "mono", text: `v${r.revision}` }),
        el("span", { text: fmtStamp(r.saved_at) }),
        el("span", { class: "muted", text: r.source }),
        el("span", { class: "title-actions" },
          el("button", { type: "button", class: "btn-chip", onclick: () => showChanges(r.revision, changes) },
             "show changes"),
          current ? el("span", { class: "tag", text: "current" })
            : el("button", { type: "button", class: "btn-chip cfg-rev-restore", disabled: cfgState.restoring,
                             onclick: () => restoreRevision(r.revision) },
                 "restore"))),
      changes);
    list.append(item);
  }
}

async function showChanges(revision, box) {
  if (!box.classList.contains("hidden")) { box.classList.add("hidden"); return; }
  let old;
  try { old = await api(`/api/settings/revision/${revision}`); } catch (e) { toast(e.message, true); return; }
  const a = flatten(old.values);
  const b = flatten(cfgState.saved);
  box.replaceChildren();
  const keys = [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((k) => k !== "schema_version").sort();
  const diff = keys.filter((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k]));
  if (!diff.length) box.append(el("div", { class: "muted", text: "The same as the current version." }));
  for (const k of diff) {
    box.append(el("div", { class: "cfg-diff mono" },
      el("span", { text: k }), " ",
      el("span", { class: "cfg-diff-old", text: cfgShow(a[k]) }), " → ",
      el("span", { class: "cfg-diff-new", text: cfgShow(b[k]) })));
  }
  box.prepend(el("div", { class: "cfg-hint", text: `Version ${revision} → current version:` }));
  box.classList.remove("hidden");
}

async function restoreRevision(revision) {
  if (cfgState.restoring) return;  // double click: one new version only
  if (cfgDirty() && !window.confirm("Some changes are not saved. Discard them and restore?")) return;
  cfgState.restoring = true;
  for (const b of document.querySelectorAll(".cfg-rev-restore")) b.disabled = true;
  try {
    const r = await api("/api/settings/restore", { method: "POST", body: { revision } });
    toast(`Version ${revision} is restored as version ${r.revision}.`);
    await afterNewVersion();
  } catch (e) {
    toast(e.message, true);
    for (const b of document.querySelectorAll(".cfg-rev-restore")) b.disabled = false;
  } finally {
    cfgState.restoring = false;
  }
}

/* ── folder picker ──────────────────────────────────────────────── */

async function openPicker(path, start, onChoose = null, kind = "dir") {
  rememberOpener("picker");
  cfgState.picker = { path, current: "", onChoose, kind };
  const file = kind === "file";
  $("#picker-title").textContent = file ? "Select a file" : "Select a folder";
  $("#btn-picker-choose").classList.toggle("hidden", file);  // a file: the click on it selects it
  $("#btn-picker-mkdir").classList.toggle("hidden", file);
  $("#picker-overlay").classList.remove("hidden");
  $("#picker-goto").value = "";
  $("#picker-goto").focus();
  loadShortcuts();
  // In a file field, the current value is the file: open its folder.
  const from = file && start ? start.replace(/\/[^/]*$/, "") || "/" : start;
  await browsePicker(from && from.startsWith("/") ? from : "");
}

function closePicker() {
  cfgState.picker = null;
  $("#picker-overlay").classList.add("hidden");
  restoreFocus("picker");
}

async function loadShortcuts() {
  const box = $("#picker-shortcuts");
  try {
    const data = await api("/api/fs/shortcuts");
    box.replaceChildren(...data.shortcuts.map((s) =>
      el("button", { type: "button", class: "btn-chip", title: s.path, onclick: () => browsePicker(s.path) }, s.label)));
  } catch { box.replaceChildren(); }
}

// Only the answer to the newest request applies: the list of the home folder can arrive
// after the folder that the user typed, and would show an old folder.
let pickerRequest = 0;

async function browsePicker(target) {
  const picker = cfgState.picker;
  const file = picker.kind === "file";
  const hidden = $("#picker-hidden").checked;
  const mine = ++pickerRequest;
  const typed = $("#picker-goto").value;
  // Before the list arrives, "New folder" and "Select" would apply to the last folder.
  const buttons = [$("#btn-picker-mkdir"), $("#btn-picker-choose")];
  const focused = buttons.find((b) => b === document.activeElement);
  buttons.forEach((b) => { b.disabled = true; });
  const ready = () => {
    if (mine !== pickerRequest) return;
    buttons.forEach((b) => { b.disabled = false; });
    if (focused && document.activeElement === document.body) focused.focus();
  };
  let data;
  try {
    data = await api(`/api/fs/dirs?path=${encodeURIComponent(target)}&files=${file}&hidden=${hidden}`);
  } catch (e) {
    if (mine !== pickerRequest) return;
    if (target) { toast(`${e.message} This is the home folder.`, true); return browsePicker(""); }
    toast(e.message, true);
    ready();
    return;
  }
  ready();
  if (mine !== pickerRequest || cfgState.picker !== picker) return;
  picker.current = data.path;
  $("#picker-path").textContent = data.path;
  // The user typed before the list arrived: keep the typed path (Enter would open a different one).
  if ($("#picker-goto").value === typed) $("#picker-goto").value = data.path;
  const join = (name) => (data.path.endsWith("/") ? `${data.path}${name}` : `${data.path}/${name}`);
  const list = $("#picker-list");
  list.replaceChildren();
  if (data.path !== data.parent) {
    list.append(el("li", {}, el("button", { type: "button", class: "picker-dir", onclick: () => browsePicker(data.parent) }, "⬆ ..")));
  }
  for (const name of data.dirs) {
    list.append(el("li", {}, el("button", { type: "button", class: "picker-dir", onclick: () => browsePicker(join(name)) }, icon("folder"), ` ${name}`)));
  }
  for (const name of data.files || []) {
    list.append(el("li", {}, el("button", { type: "button", class: "picker-dir picker-file", onclick: () => { picker.current = join(name); choosePicker(); } }, icon("file"), ` ${name}`)));
  }
  if (!data.dirs.length && !(data.files || []).length) list.append(el("li", { class: "muted", text: file ? "Nothing here." : "There are no subfolders." }));
}

async function makeFolder() {
  const picker = cfgState.picker;
  if (!picker) return;
  const name = window.prompt("Name of the new folder:");
  if (!name) return;
  try {
    const made = await api("/api/fs/mkdir", { method: "POST", body: { parent: picker.current, name } });
    await browsePicker(made.path);
  } catch (e) { toast(e.message, true); }
}

function choosePicker() {
  if (!cfgState.picker) return;
  const { path, current, onChoose } = cfgState.picker;
  closePicker();
  if (onChoose) { onChoose(current); return; }  // a different use of the picker (scan of the catalog)
  cfgSet(cfgState.values, path, current);
  delete cfgState.errors[path.join(".")];
  renderSettings();
  const input = document.getElementById(`cfg-${path.join("-")}`);  // the button of the folder is a new element
  if (input) input.focus();
}

function bindSettings() {
  $("#btn-settings-open").addEventListener("click", () => openSettings().catch((e) => toast(e.message, true)));
  $("#btn-settings-edit").addEventListener("click", () => openSettings("paths").catch((e) => toast(e.message, true)));
  $("#btn-settings-close").addEventListener("click", closeSettings);
  $("#btn-settings-save").addEventListener("click", saveSettings);
  $("#btn-settings-discard").addEventListener("click", () => {
    cfgState.values = structuredClone(cfgState.saved);
    cfgState.errors = {};
    cfgState.drafts = {};
    renderSettings();
  });
  $("#btn-picker-cancel").addEventListener("click", closePicker);
  $("#btn-picker-choose").addEventListener("click", choosePicker);
  $("#btn-picker-mkdir").addEventListener("click", makeFolder);
  $("#picker-hidden").addEventListener("change", () => browsePicker(cfgState.picker.current));
  $("#picker-goto").addEventListener("keydown", (e) => { if (e.key === "Enter") browsePicker(e.target.value.trim()); });
}
