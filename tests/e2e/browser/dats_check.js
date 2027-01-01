// DATs da internet e pacote no painel (EVS-WO-008), num navegador de verdade.
// Uso: node dats_check.js <url> [pasta para a captura de tela]
const { chromium } = require("playwright");

(async () => {
  const [url, shots] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  page.on("console", (m) => { if (m.type() === "error" && !/Failed to load resource/.test(m.text())) problems.push(`console: ${m.text()}`); });
  page.on("response", (r) => { if (r.status() >= 400 && /\/api\/(dats|archive)/.test(r.url())) problems.push(`http ${r.status()} ${r.url()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
  });
  await page.goto(url);
  await page.waitForFunction(() => /Nenhum DAT baixado/.test(document.querySelector("#dats-summary").textContent));
  out.summary = await page.textContent("#dats-summary");

  await page.click("#nav-catalog");
  await page.click("#btn-dats-fetch");
  out.fetchTitle = await page.textContent("#cmd-title");
  out.sources = await page.locator("#cmd-source option").allTextContents();
  await page.click("#btn-cmd-close");

  await page.click("#btn-dats-pack");
  out.packTitle = await page.textContent("#cmd-title");
  out.dryChecked = await page.isChecked("#cmd-dry");
  if (shots) await page.screenshot({ path: `${shots}/dats.png` });
  out.cancelHiddenIdle = (await page.locator("#btn-cmd-cancel").count()) === 1 && await page.isHidden("#btn-cmd-cancel");
  let packPosts = 0;
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/api/archive/pack")) packPosts += 1; });
  await page.dblclick("#btn-cmd-run");  // clique duplo: um comando só
  await page.waitForFunction(() => /Concluído|Terminou com erro/.test(document.querySelector("#cmd-log").textContent), null, { timeout: 60000 });
  out.log = await page.textContent("#cmd-log");
  out.packPosts = packPosts;
  // Cada campo do diálogo de comando tem um <label for> (nome acessível; clicar foca).
  await page.click("#btn-cmd-close");
  await page.click("#btn-dats-fetch");
  out.unlabeled = await page.evaluate(() => [...document.querySelectorAll("#cmd-form input, #cmd-form select, #cmd-form textarea")]
    .filter((e) => e.type !== "checkbox" && !(e.id && document.querySelector(`label[for="${e.id}"]`))).map((e) => e.id || e.name));
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
