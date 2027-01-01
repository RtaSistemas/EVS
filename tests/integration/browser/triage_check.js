// Triagem com miniaturas no painel (EVS-WO-007 T3): as imagens têm que carregar de verdade.
// Uso: node triage_check.js <url>
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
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
  await page.waitForFunction(() => /vazias: |duplicadas: /.test(document.querySelector("#tri-summary").textContent));
  out.summary = await page.textContent("#tri-summary");
  await page.click("#nav-images");
  await page.click("#btn-tri-open");
  await page.waitForSelector("#tri-overlay:not(.hidden) .tri-item img");
  await page.waitForFunction(() => [...document.querySelectorAll(".tri-item img")].every((i) => i.complete && i.naturalWidth > 0), null, { timeout: 30000 });
  out.images = await page.locator(".tri-item img").count();
  out.headings = await page.locator(".tri-h").allTextContents();
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
