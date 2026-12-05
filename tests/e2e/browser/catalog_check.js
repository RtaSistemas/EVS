// Catálogo e benchmark no painel (EVS-WO-007 T2/T4), num navegador de verdade.
// Uso: node catalog_check.js <url> <pasta de roms>
const { chromium } = require("playwright");

(async () => {
  const [url, roms] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage();
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
  });
  await page.goto(url);
  await page.waitForFunction(() => /Ainda não existe/.test(document.querySelector("#cat-summary").textContent));
  out.before = await page.textContent("#cat-summary");

  await page.click("#btn-bench-open");
  out.benchTitle = await page.textContent("#cmd-title");
  out.benchFields = await page.locator("#cmd-form input, #cmd-form select").count();
  await page.click("#btn-cmd-close");

  await page.click("#btn-cat-scan");
  await page.fill("#cmd-path", roms);
  await page.fill("#cmd-device", "pc");
  await page.click("#btn-cmd-run");
  await page.waitForFunction(() => /Concluído|Terminou com erro/.test(document.querySelector("#cmd-log").textContent), null, { timeout: 60000 });
  out.log = await page.textContent("#cmd-log");
  await page.click("#btn-cmd-close");
  await page.waitForFunction(() => /volume/.test(document.querySelector("#cat-summary").textContent), null, { timeout: 15000 });
  out.after = await page.textContent("#cat-summary");
  out.rows = await page.locator("#cat-table tbody tr").count();
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
