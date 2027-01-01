// Catalog and benchmark in the panel (EVS-WO-007 T2/T4), in a real browser.
// Use: node catalog_check.js <url> <folder of roms>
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
  await page.waitForFunction(() => /There is no catalog yet/.test(document.querySelector("#cat-summary").textContent));
  out.before = await page.textContent("#cat-summary");

  await page.click("#nav-images");
  await page.click("#btn-bench-open");
  out.benchTitle = await page.textContent("#cmd-title");
  out.benchFields = await page.locator("#cmd-form input, #cmd-form select").count();
  await page.click("#btn-cmd-close");

  await page.click("#nav-catalog");
  await page.click("#btn-cat-scan");
  await page.fill("#cmd-path", roms);
  await page.fill("#cmd-device", "pc");
  await page.click("#btn-cmd-run");
  await page.waitForFunction(() => /Completed|Stopped with an error/.test(document.querySelector("#cmd-log").textContent), null, { timeout: 60000 });
  out.log = await page.textContent("#cmd-log");
  await page.click("#btn-cmd-close");
  await page.waitForFunction(() => /volume/.test(document.querySelector("#cat-summary").textContent), null, { timeout: 15000 });
  out.after = await page.textContent("#cat-summary");
  out.rows = await page.locator("#cat-table tbody tr").count();
  out.head = await page.textContent("#cat-table thead");

  // Nothing goes away without a message (D31).
  await page.waitForFunction(() => /of 502/.test(document.querySelector("#pv-count").textContent));
  out.triage = await page.textContent("#tri-summary");
  out.pvBefore = await page.textContent("#pv-count");
  await page.click("#nav-images");
  await page.fill("#pv-filter", "I501");
  await page.waitForFunction(() => document.querySelectorAll("#pv-image option").length === 1);
  out.pvOptions = await page.locator("#pv-image option").count();
  out.pvAfter = await page.textContent("#pv-count");
  out.trimmedBefore = await page.locator("#log-trimmed").evaluate((n) => n.classList.contains("hidden"));
  await page.evaluate(() => {
    for (let i = 0; i < 3005; i++) appendLog({ level: "INFO", logger: "t", msg: `l${i}`, ts: 0 });
  });
  await page.waitForFunction(() => document.querySelectorAll("#log-output .log-line").length === 3000);
  out.trimmedAfter = await page.locator("#log-trimmed").evaluate((n) => n.classList.contains("hidden"));
  await page.route("**/api/catalog", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    body.volumes[0].last_status = "cancelled";
    await route.fulfill({ response: res, json: body });
  });
  await page.click("#nav-catalog");
  await page.click("#btn-cat-refresh");
  await page.waitForFunction(() => /is not complete/.test(document.querySelector("#cat-summary").textContent));
  out.partial = await page.textContent("#cat-summary");
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
