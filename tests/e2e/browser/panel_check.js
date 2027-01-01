// Open the panel, run a simulation, and fail on a console error or a CSP violation.
// Use: node panel_check.js <url>   (needs the Node package "playwright")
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
  await page.waitForFunction(() => /Completed|error/.test(document.querySelector("#job-badge").textContent), null, { timeout: 30000 });
  const badge = await page.textContent("#job-badge");
  // load() waits for the file; it gives an empty list if the font is not in style.css.
  const fontsOk = await page.evaluate(async () => {
    const wanted = ["400 16px Inter", '700 25px "Barlow Condensed"', '16px "Share Tech Mono"'];
    const faces = await Promise.all(wanted.map((f) => document.fonts.load(f)));
    await document.querySelector(".logo img").decode();
    return faces.every((list) => list.length > 0);
  }).catch(() => false);
  await browser.close();
  console.log(JSON.stringify({ badge, fontsOk, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
