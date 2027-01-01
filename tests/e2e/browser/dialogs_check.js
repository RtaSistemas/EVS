// Diálogos pelo teclado e nomes acessíveis (rodada de qualidade 2).
// Uso: node dialogs_check.js <url>
const { chromium } = require("playwright");

(async () => {
  const [url] = process.argv.slice(2);
  const problems = [];
  const out = { dialogs: {} };
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) =>
    console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`)));
  await page.goto(url);
  await page.waitForSelector(".step-list input");
  await page.waitForTimeout(800);

  // Todo controle visível tem nome (texto, aria-label, title ou <label>); nenhum id repetido.
  out.unnamed = await page.evaluate(() => {
    const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
    const named = (e) => (e.getAttribute("aria-label") || e.getAttribute("title") || e.textContent || "").trim()
      || (e.id && document.querySelector(`label[for="${e.id}"]`)) || e.closest("label") || e.placeholder;
    return [...document.querySelectorAll("button, input:not([type=hidden]), select, textarea")]
      .filter(vis).filter((e) => !named(e)).map((e) => e.id || e.className);
  });
  out.duplicateIds = await page.evaluate(() => {
    const seen = {};
    for (const e of document.querySelectorAll("[id]")) seen[e.id] = (seen[e.id] || 0) + 1;
    return Object.keys(seen).filter((k) => seen[k] > 1);
  });

  // Cada diálogo: o foco entra ao abrir, Esc fecha, o foco volta para quem abriu.
  for (const [opener, overlay, area] of [
    ["#btn-settings-open", "#settings-overlay", "run"],
    ["#btn-tools-open", "#tools-overlay", "system"],
    ["#btn-dats-fetch", "#cmd-overlay", "catalog"],
  ]) {
    await page.click(`#nav-${area}`);
    await page.focus(opener);
    await page.keyboard.press("Enter");
    await page.waitForSelector(`${overlay}:not(.hidden)`);
    await page.waitForTimeout(600);
    const r = { focusInside: await page.evaluate((o) => document.querySelector(o).contains(document.activeElement), overlay) };
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    r.escCloses = await page.evaluate((o) => document.querySelector(o).classList.contains("hidden"), overlay);
    r.focusBack = await page.evaluate((b) => document.activeElement === document.querySelector(b), opener);
    out.dialogs[opener] = r;
    if (!r.escCloses) await page.click(`${overlay} .modal-head .btn-ghost`);
  }
  // Configurações: digitar num campo e apertar Tab leva ao próximo campo (o redesenho
  // da tela não pode jogar o foco para o topo da página).
  await page.click("#btn-settings-open");
  await page.click('.nav-item:has-text("Pastas")');
  const first = page.locator("#settings-body input.cfg-input").first();
  await first.click();
  await first.fill("/tmp/qualquer");
  await page.keyboard.press("Tab");
  await page.waitForTimeout(100);
  out.tabStaysInSettings = await page.evaluate(() =>
    !!document.activeElement.closest("#settings-overlay") && document.activeElement.id !== "cfg-paths-dat_file");
  page.once("dialog", (d) => d.accept());  // "descartar as mudanças?"
  await page.keyboard.press("Escape");
  await page.waitForSelector("#settings-overlay.hidden", { state: "attached" });

  // A config muda depois que a página abriu (outra aba, terminal): a confirmação de
  // "Executar" tem que avisar o que o step apaga AGORA, não o que apagava ao abrir.
  await page.evaluate(async () => {
    const cur = await (await fetch("/api/settings")).json();
    const values = structuredClone(cur.values);
    values.compress = { ...(values.compress || {}), delete_original: true };
    const r = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ values, expected: cur.revision }) });
    if (!r.ok) throw new Error(`gravar: ${r.status} ${await r.text()}`);
  });
  await page.click("#nav-run");
  await page.click("#btn-preset-none");
  await page.locator('#step-list input[value="compress_roms"]').check({ force: true });
  await page.locator('input[name="mode"][value="normal"]').check({ force: true });
  await page.click("#btn-run");
  await page.waitForSelector("#missing-overlay:not(.hidden), #confirm-overlay:not(.hidden)");
  if (await page.isVisible("#missing-overlay")) await page.click("#btn-missing-run");
  await page.waitForSelector("#confirm-overlay:not(.hidden)");
  out.confirm = await page.textContent("#confirm-list");
  await page.click("#btn-confirm-cancel");

  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
