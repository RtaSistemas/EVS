// Open the panel, make a preview of a preset, and check the two pictures (WO-003 T11).
// Use: node preview_check.js <url>   (needs the Node package "playwright")
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
  const problems = [];
  const browser = await chromium.launch();
  const page = await browser.newPage();
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
  });
  await page.goto(url);
  await page.waitForFunction(() => document.querySelectorAll("#pv-image option").length > 0
    && document.querySelectorAll("#pv-preset option").length > 0);
  await page.click("#nav-images");
  await page.selectOption("#pv-preset", "sharpen_strong");
  await page.click("#btn-preview");
  await page.waitForFunction(() => {
    const a = document.querySelector("#pv-before"), b = document.querySelector("#pv-after");
    return a.complete && b.complete && a.naturalWidth > 0 && b.naturalWidth > 0;
  }, null, { timeout: 30000 });
  await page.fill("#pv-slider", "80");
  const width = await page.evaluate(() => document.querySelector("#pv-after-wrap").style.width);
  await browser.close();
  console.log(JSON.stringify({ width, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
