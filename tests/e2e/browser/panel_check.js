// Abre o painel, roda uma simulação e falha em erro de console ou violação de CSP.
// Uso: node panel_check.js <url>   (precisa do pacote "playwright" do Node)
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
  const problems = [];
  const browser = await chromium.launch();
  const page = await browser.newPage();
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("requestfailed", (r) => problems.push(`requestfailed: ${r.url()}`));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
  });
  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.click("#btn-preset-none");
  await page.check('.step-list input[value="compare_folders"]');
  await page.click("#btn-run");
  await page.waitForFunction(() => /Conclu|erro/.test(document.querySelector("#job-badge").textContent), null, { timeout: 30000 });
  const badge = await page.textContent("#job-badge");
  const fontsOk = await page.evaluate(() => document.fonts.check('16px "Exo 2"'));
  await browser.close();
  console.log(JSON.stringify({ badge, fontsOk, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
