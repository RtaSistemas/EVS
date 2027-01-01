// Cartão Originais (EVS-WO-007 T0) e a opção de reverificar (T1) num navegador de verdade.
// Uso: node originals_check.js <url> [unplugged]   (os diálogos de confirmação são aceitos)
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
  const dialogs = [];
  page.on("dialog", (d) => { dialogs.push(d.message()); d.accept(); });
  await page.goto(url);
  await page.waitForFunction(() => /arquivo\(s\) guardado/.test(document.querySelector("#orig-summary").textContent));
  await page.click("#nav-results");
  out.summary = await page.textContent("#orig-summary");
  if (process.argv[3] === "unplugged") {
    await page.fill("#orig-days", "1");
    await page.click("#btn-orig-purge");
    await page.waitForFunction(() => /Nada a apagar/.test(document.body.textContent));
    out.said = await page.evaluate(() => document.body.innerText);
    out.dialogs = dialogs;
    await browser.close();
    console.log(JSON.stringify({ ...out, problems }));
    process.exit(problems.length ? 1 : 0);
  }
  out.reverifyDefault = await page.isChecked("#opt-reverify");
  await page.click('.orig-row button:has-text("Restaurar")');
  await page.waitForFunction(() => document.querySelector("#orig-summary").textContent === "Nada guardado.");
  out.after = await page.textContent("#orig-summary");
  out.dialogs = dialogs;
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
