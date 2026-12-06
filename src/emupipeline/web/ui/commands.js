/* ============================================================
   EmuPipeline Control Center — commands.js  (EVS-WO-007 T2/T4)
   Benchmark do upscale e catálogo de ROMs. Os comandos são os do terminal,
   rodados pelo servidor; a saída chega pelo evento "cmd".
   Usa $, el, api, toast, fmtSize, shortPath (app.js) e openPicker (settings.js).
   ============================================================ */
"use strict";

const cmdState = { kind: null, running: false };

const CMD_TITLE = {
  "upscale-bench": "Benchmark do upscale",
  "catalog-scan": "Catálogo: varrer uma pasta",
  "catalog-import-dat": "Catálogo: importar DAT",
};

function field(label, input, help) {
  return el("div", { class: "field" }, el("label", { text: label }), input,
    help ? el("div", { class: "cfg-hint", text: help }) : null);
}

function openCommand(kind) {
  cmdState.kind = kind;
  $("#cmd-title").textContent = CMD_TITLE[kind];
  const form = $("#cmd-form");
  form.replaceChildren();
  if (kind === "upscale-bench") {
    form.append(
      el("p", { class: "hint", text: "Reduz algumas imagens da biblioteca, amplia de volta com cada modelo e compara com a original. Menor RMSE = mais fiel. Leva alguns minutos." }),
      field("Modelos (vazio: todos)", el("input", { id: "cmd-models", type: "text", class: "cfg-input mono", placeholder: "realesrgan-x4plus,realesrgan-x4plus-anime" }), "Separados por vírgula."),
      field("Tamanhos de bloco (tile)", el("input", { id: "cmd-tiles", type: "text", class: "cfg-input mono", value: "0" }), "0 é automático; menor usa menos memória de vídeo. Ex.: 0,128,256."),
      field("Imagens", el("input", { id: "cmd-images", type: "number", class: "cfg-input", min: 1, max: 50, value: 5 })),
      field("Escala", el("select", { id: "cmd-scale", class: "cfg-input" },
        el("option", { value: "", text: "a da configuração" }), ...[2, 3, 4].map((n) => el("option", { value: n, text: `${n}x` })))));
  } else if (kind === "catalog-scan") {
    const path = el("input", { id: "cmd-path", type: "text", class: "cfg-input mono", placeholder: "/run/media/…/Emulation/roms" });
    form.append(
      el("p", { class: "hint", text: "Só lê os ROMs; grava apenas no catálogo. Uma varredura nova pula os arquivos que não mudaram." }),
      field("Pasta de ROMs", el("div", { class: "cfg-path" }, path,
        el("button", { type: "button", class: "btn-chip", "aria-label": "Escolher pasta", onclick: () => openPicker(["cmd"], path.value, (v) => { path.value = v; }) }, "📁"))),
      field("Dispositivo", el("input", { id: "cmd-device", type: "text", class: "cfg-input mono", placeholder: "steamdeck" }), "Nome livre: pc, steamdeck, hd-1…"),
      field("Sistema (se a pasta é de um só)", el("input", { id: "cmd-system", type: "text", class: "cfg-input mono", placeholder: "psx" })),
      field("Threads", el("input", { id: "cmd-threads", type: "number", class: "cfg-input", min: 1, max: 16, value: 1 }), "Use 4 ou mais em SSD."),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-full", type: "checkbox" }), " Hash completo também dos arquivos grandes (lento)"),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-rescan", type: "checkbox" }), " Reler tudo, mesmo o que não mudou"),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-dry", type: "checkbox" }), " Só contar os arquivos (não lê o conteúdo)"));
  } else {
    const dats = el("textarea", { id: "cmd-dats", class: "cfg-input mono", rows: 3, placeholder: "/home/deck/dats/Nintendo - SNES.dat" });
    form.append(
      el("p", { class: "hint", text: "Sem DAT, nada é identificado. Aceita No-Intro, Redump, MAME e FBNeo." }),
      field("Arquivos DAT (um caminho por linha)", el("div", { class: "cfg-path" }, dats,
        el("button", { type: "button", class: "btn-chip", "aria-label": "Escolher arquivo DAT", title: "Adiciona o arquivo escolhido",
          onclick: () => openPicker(["cmd"], "", (v) => { dats.value = (dats.value.trim() ? `${dats.value.trim()}\n` : "") + v; }, "file") }, "📄"))));
  }
  $("#cmd-log").textContent = "";
  $("#cmd-overlay").classList.remove("hidden");
  refreshCommandButton();
}

function closeCommand() { $("#cmd-overlay").classList.add("hidden"); }

function refreshCommandButton() {
  $("#btn-cmd-run").disabled = cmdState.running;
  $("#btn-cmd-run").textContent = cmdState.running ? "Rodando…" : "Executar";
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
  return ["/api/catalog/import-dat", { files: v("cmd-dats").split("\n").map((x) => x.trim()).filter(Boolean) }];
}

async function runCommand() {
  const [url, body] = commandBody();
  $("#cmd-log").textContent = "";
  try {
    await api(url, { method: "POST", body });
    cmdState.running = true;
    refreshCommandButton();
  } catch (e) { toast(e.message, true); }
}

function applyCmdEvent(ev) {
  const log = $("#cmd-log");
  log.textContent += `${ev.line}\n`;
  log.scrollTop = log.scrollHeight;
}

function applyCmdJob(job) {
  cmdState.running = job.status === "running";
  refreshCommandButton();
  if (job.status === "running") return;
  const ok = job.status === "done";
  $("#cmd-log").textContent += ok ? "\n✓ Concluído.\n" : `\n✗ Terminou com erro (código ${job.returncode}).\n`;
  if (ok) loadCatalog();
}

/* ── resumo do catálogo ─────────────────────────────────────────── */

async function loadCatalog() {
  let data;
  try { data = await api("/api/catalog"); } catch (e) { $("#cat-summary").textContent = e.message; return; }
  const summary = $("#cat-summary");
  if (!data.exists) { summary.textContent = "Ainda não existe. Importe um DAT e varra uma pasta."; $("#cat-table").replaceChildren(); return; }
  const units = data.systems.reduce((n, s) => n + s.units, 0);
  const known = data.systems.reduce((n, s) => n + s.identified, 0);
  summary.textContent = `${data.volumes.length} volume(s) · ${data.dats.length} DAT(s) · ${units ? Math.round(100 * known / units) : 0}% identificado`;
  const rows = data.systems.map((s) => el("tr", {},
    el("td", { text: s.device }), el("td", { text: s.system }),
    el("td", { class: "num", text: s.files }), el("td", { class: "num", text: fmtSize(s.bytes) }),
    el("td", { class: "num", text: s.units ? `${Math.round(100 * s.identified / s.units)}%` : "—" }),
    el("td", { class: "num", text: s.errors || "" })));
  $("#cat-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Dispositivo", "Sistema", "Arquivos", "Tamanho", "Identif.", "Erros"].map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows));
}

function bindCommands() {
  $("#btn-bench-open").addEventListener("click", () => openCommand("upscale-bench"));
  $("#btn-cat-scan").addEventListener("click", () => openCommand("catalog-scan"));
  $("#btn-cat-dat").addEventListener("click", () => openCommand("catalog-import-dat"));
  $("#btn-cat-refresh").addEventListener("click", loadCatalog);
  $("#btn-cmd-close").addEventListener("click", closeCommand);
  $("#btn-cmd-run").addEventListener("click", runCommand);
}
