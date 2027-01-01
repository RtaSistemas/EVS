// Rodada de correções da interface (auditoria 3): erros sem campo, conflito 409,
// JSON pela metade, cliques duplos, erro geral da execução, foco nos diálogos,
// comando rodando e relatórios isolados.
// Uso: node fixes_check.js <url> <settings|panel|focus|reports> [largura altura]
const { chromium } = require("playwright");

(async () => {
  const [url, mode, w, h] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: Number(w) || 1366, height: Number(h) || 768 } });
  // Recusas esperadas (409, 422, 404 de relatório) aparecem como erro de rede no console.
  const expected = /status of (409|422|404)/;
  page.on("console", (m) => { if (m.type() === "error" && !expected.test(m.text())) problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) =>
    console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`)));
  const dialogs = [];
  page.on("dialog", (d) => { dialogs.push(d.message()); d.accept(); });
  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.waitForTimeout(500);

  if (mode === "settings") {
    await page.click("#btn-settings-open");
    await page.waitForFunction(() => /^Versão \d+ /.test(document.querySelector("#settings-where").textContent));

    // 1 e 2: erro sem campo (banner), erro de grupo e erro abaixo de um campo JSON.
    await page.route("**/api/settings", (route) => {
      if (route.request().method() !== "POST") return route.continue();
      return route.fulfill({ status: 422, contentType: "application/json", body: JSON.stringify({ errors: [
        { field: "(config)", message: "configuração inteira recusada" },
        { field: "imaging", message: "grupo imaging recusado" },
        { field: "imaging.presets.meu", message: "operação desconhecida no preset" },
      ] }) });
    });
    await page.click('.nav-item:has-text("Pastas")');
    await page.fill("#cfg-paths-images", "/srv/outra-pasta");
    await page.press("#cfg-paths-images", "Tab");
    await page.click("#btn-settings-save");
    await page.waitForSelector(".cfg-banner");
    out.banner = await page.textContent(".cfg-banner");
    out.sectionAfter422 = await page.evaluate(() => cfgState.section);
    await page.evaluate(() => { cfgState.section = "imaging"; renderSettings(); });
    out.imagingErrors = await page.$$eval("#settings-body .cfg-error", (l) => l.map((x) => x.textContent));
    out.bannerInImaging = await page.textContent(".cfg-banner");
    await page.unroute("**/api/settings");

    // 6: JSON pela metade não some; a tela continua "com mudanças".
    await page.click("#btn-settings-discard");
    await page.fill("#cfg-imaging-presets", '{"meu": [');
    await page.press("#cfg-imaging-presets", "Tab");
    await page.waitForTimeout(100);
    out.draftKept = await page.inputValue("#cfg-imaging-presets");
    out.draftError = await page.textContent("#settings-body .cfg-error");
    out.draftDirty = await page.isVisible("#settings-dirty");
    out.draftSaveEnabled = await page.isEnabled("#btn-settings-save");
    await page.evaluate(() => { cfgState.section = "paths"; renderSettings(); cfgState.section = "imaging"; renderSettings(); });
    out.draftAfterRedraw = await page.inputValue("#cfg-imaging-presets");
    dialogs.length = 0;
    await page.click("#btn-settings-close");  // confirma "descartar?" (aceito)
    out.closeAsked = dialogs.length === 1;
    await page.click("#btn-settings-open");
    await page.waitForFunction(() => /^Versão \d+ /.test(document.querySelector("#settings-where").textContent));

    // 5: 409 (outra aba gravou): relê, mantém o que o usuário editou, a segunda tentativa grava.
    await page.evaluate(() => { cfgState.section = "videos"; renderSettings(); });
    await page.fill("#cfg-videos-crf", "21");
    await page.press("#cfg-videos-crf", "Tab");
    await page.evaluate(async () => {
      const cur = await (await fetch("/api/settings")).json();
      const values = structuredClone(cur.values);
      values.global = { ...(values.global || {}), logging_level: "DEBUG" };
      const r = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ values, expected: cur.revision }) });
      if (!r.ok) throw new Error(`outra aba: ${r.status}`);
    });
    await page.click("#btn-settings-save");
    await page.waitForFunction(() => /revise/i.test(document.querySelector("#toast").textContent));
    out.conflictToast = await page.textContent("#toast");
    out.keptAfterConflict = await page.inputValue("#cfg-videos-crf");
    await page.click("#btn-settings-save");
    await page.waitForFunction(() => /gravada/.test(document.querySelector("#toast").textContent));
    out.secondSave = await page.textContent("#toast");
    out.mergedLogLevel = await page.evaluate(async () =>
      ((await (await fetch("/api/settings")).json()).values.global || {}).logging_level);

    // 7: duplo clique em "restaurar" grava uma versão só.
    const before = await page.evaluate(async () => (await (await fetch("/api/settings/history")).json()).revisions.length);
    await page.click('.nav-item:has-text("Histórico")');
    await page.waitForSelector('.cfg-rev button:has-text("restaurar")');
    await page.locator('.cfg-rev button:has-text("restaurar")').first().dblclick();
    await page.waitForTimeout(1500);
    out.restoreAdded = await page.evaluate(async (b) =>
      (await (await fetch("/api/settings/history")).json()).revisions.length - b, before);
  }

  if (mode === "panel") {
    // 10: uma recusa (409) não apaga o log da execução anterior.
    await page.locator('input[name="mode"][value="dry-run"]').check({ force: true });
    await page.click("#btn-preset-none");
    await page.locator('#step-list input[value="compare_folders"]').check({ force: true });
    await page.click("#btn-run");
    await page.waitForSelector("#job-badge.badge-ok, #job-badge.badge-error", { timeout: 20000 });
    await page.waitForTimeout(300);
    const linesBefore = await page.locator("#log-output > *").count();
    await page.route("**/api/run", (route) => route.fulfill({ status: 409, contentType: "application/json",
      body: JSON.stringify({ detail: "Espere a instalação de ferramentas terminar." }) }));
    await page.click("#btn-run");
    await page.waitForTimeout(500);
    out.logKept = linesBefore > 0 && (await page.locator("#log-output > *").count()) >= linesBefore;
    await page.unroute("**/api/run");

    // 10: com um comando rodando, Executar fica desligado.
    await page.evaluate(() => { cmdState.running = true; refreshCommandButton(); refreshRunButton(); });
    out.runDisabledWhileCommand = await page.isDisabled("#btn-run");
    await page.evaluate(() => { cmdState.running = false; refreshRunButton(); });
    out.runEnabledAfter = await page.isEnabled("#btn-run");

    // 12: reabrir o diálogo de um comando que roda não apaga o log nem o formulário.
    await page.click("#nav-catalog");
    await page.click("#btn-cat-scan");
    await page.fill("#cmd-path", "/srv/roms-que-rodam");
    await page.evaluate(() => { cmdState.running = true; refreshCommandButton(); $("#cmd-log").textContent = "linha viva\n"; });
    await page.click("#btn-cmd-close");
    await page.click("#btn-cat-scan");
    out.cmdLog = await page.textContent("#cmd-log");
    out.cmdPath = await page.inputValue("#cmd-path");
    await page.click("#btn-cmd-close");
    await page.click("#btn-dats-fetch");  // outro comando, com este rodando: mostra o que roda
    out.cmdTitleOther = await page.textContent("#cmd-title");
    await page.evaluate(() => { cmdState.running = false; refreshCommandButton(); refreshRunButton(); });
    await page.click("#btn-cmd-close");

    // 8: duplo clique em Instalar manda um pedido só.
    let installs = 0;
    await page.route("**/api/tools/run", async (route) => {
      installs += 1;
      await new Promise((r) => setTimeout(r, 400));
      await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ job: { id: "x" } }) });
    });
    await page.click("#nav-system");
    await page.click("#btn-tools-open");
    await page.waitForSelector("#tools-rows tr");
    await page.evaluate(() => {
      toolsState.plan = { action: "install", prefix: "user", latest: false, needsPassword: false,
        plans: [{ tool: "chdman", up_to_date: false }] };
      updateToolsPrimary();
    });
    await page.dblclick("#btn-tools-install");
    await page.waitForTimeout(800);
    out.installPosts = installs;
    await page.evaluate(() => { toolsState.busy = false; updateToolsPrimary(); refreshRunButton(); });
    await page.click("#btn-tools-close");
    await page.click("#nav-run");

    // 9: execução que falha inteira (lock da biblioteca) mostra o motivo.
    await page.locator('input[name="mode"][value="normal"]').check({ force: true });
    await page.click("#btn-run");
    await page.waitForSelector("#confirm-overlay:not(.hidden), #missing-overlay:not(.hidden)");
    if (await page.isVisible("#missing-overlay")) await page.click("#btn-missing-run");
    await page.click("#btn-confirm-ok");
    await page.waitForSelector("#job-badge.badge-error", { timeout: 20000 });
    await page.waitForTimeout(300);
    out.jobError = (await page.textContent("#job-error").catch(() => "")) || "";
    out.jobErrorVisible = await page.isVisible("#job-error").catch(() => false);
  }

  if (mode === "focus") {
    const inside = (sel) => page.evaluate((s) => document.querySelector(s).contains(document.activeElement), sel);
    // Seletor de pasta: o foco entra, Esc fecha só o seletor e o foco volta ao botão 📁.
    await page.click("#btn-settings-open");
    await page.click('.nav-item:has-text("Pastas")');
    const opener = 'button[aria-label="Escolher pasta para paths.images"]';
    await page.focus(opener);
    await page.keyboard.press("Enter");
    await page.waitForSelector("#picker-overlay:not(.hidden) .picker-dir");
    await page.waitForTimeout(300);
    out.pickerFocusInside = await inside("#picker-overlay");
    for (let i = 0; i < 40; i += 1) await page.keyboard.press("Tab");
    out.pickerTabInside = await inside("#picker-overlay");
    await page.keyboard.press("Shift+Tab");
    out.pickerShiftTabInside = await inside("#picker-overlay");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(100);
    out.pickerClosed = await page.evaluate(() => document.querySelector("#picker-overlay").classList.contains("hidden"));
    out.settingsStillOpen = await page.evaluate(() => !document.querySelector("#settings-overlay").classList.contains("hidden"));
    out.pickerFocusBack = await page.evaluate((s) => document.activeElement === document.querySelector(s), opener);
    // Escolher pela tela: o foco volta ao campo (o botão foi redesenhado).
    await page.click(opener);
    await page.waitForSelector("#picker-overlay:not(.hidden) .picker-dir");
    await page.click("#btn-picker-choose");
    await page.waitForTimeout(100);
    out.chooseFocus = await page.evaluate(() => document.activeElement && document.activeElement.closest("#settings-body") !== null);
    // Tab nas Configurações não sai do diálogo.
    for (let i = 0; i < 80; i += 1) await page.keyboard.press("Tab");
    out.settingsTabInside = await inside("#settings-overlay");
    if (await page.isEnabled("#btn-settings-discard")) await page.click("#btn-settings-discard");
    await page.keyboard.press("Escape");
    await page.waitForSelector("#settings-overlay.hidden", { state: "attached" });

    // Faltam ferramentas: Voltar devolve o foco ao botão Executar; Tab fica no diálogo.
    await page.click("#btn-preset-none");
    await page.locator('#step-list input[value="compare_folders"]').check({ force: true });
    await page.focus("#btn-run");
    await page.evaluate(() => openMissing(buildPayload(), [{ menu_number: 1, label: "X", missing_tools: [{ id: "chdman", label: "chdman" }] }]));
    for (let i = 0; i < 7; i += 1) await page.keyboard.press("Tab");
    out.missingTabInside = await inside("#missing-overlay");
    await page.click("#btn-missing-back");
    out.missingFocusBack = await page.evaluate(() => document.activeElement === document.querySelector("#btn-run"));
  }

  if (mode === "reports") {
    for (const name of ["audit_report.html", "triagem-teste.html", "evil.html"]) {
      const p = await browser.newPage({ viewport: { width: Number(w) || 1366, height: Number(h) || 768 } });
      const msgs = [];
      p.on("console", (m) => msgs.push(m.text()));
      p.on("dialog", (d) => { msgs.push(`dialog ${d.message()}`); d.accept(); });
      const resp = await p.goto(`${url}api/reports/${name}`);
      await p.waitForTimeout(500);
      out[name] = {
        status: resp.status(),
        title: await p.title(),
        background: await p.evaluate(() => getComputedStyle(document.body).backgroundColor),
        images: await p.$$eval("img", (l) => l.map((i) => i.naturalWidth)),
        refused: msgs.filter((m) => /Refused|CSP|Blocked/i.test(m)),
        dialogs: msgs.filter((m) => m.startsWith("dialog")),
      };
      await p.close();
    }
    out.jsStatus = (await page.request.get(`${url}api/reports/evil.js`)).status();
  }

  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
