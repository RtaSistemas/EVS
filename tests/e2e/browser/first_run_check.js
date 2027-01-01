// The first time in the panel: configure only what is necessary, convert real covers, and undo.
// Use: node first_run_check.js <url> <base folder with media/covers/*.png>
const { chromium } = require("playwright");

(async () => {
  const [url, base] = process.argv.slice(2);
  const problems = [];
  const out = { dialogs: [] };
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  page.setDefaultTimeout(10000);
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("dialog", (d) => { out.dialogs.push(d.message()); d.accept(); });

  await page.goto(url);
  // 1. The first screen asks for a small number of items, with clear names.
  await page.waitForSelector("#settings-body .cfg-field");
  out.fields = await page.locator("#settings-body .cfg-label").allTextContents();
  out.keys = await page.locator("#settings-body .cfg-key").allTextContents();
  await page.fill("#cfg-global-base_dir", base);
  await page.press("#cfg-global-base_dir", "Tab");
  await page.click("#btn-settings-save");
  await page.waitForSelector("#settings-overlay", { state: "hidden" });

  // 2. The list of steps is visible, and only the steps that can run are selected.
  const step = (id) => page.locator(`input[value="${id}"]`);
  await page.waitForFunction(() => document.querySelector('.step-list input[value="convert_webp"]').checked
    && !document.querySelector('.step-list input[value="dat_split"]').checked);
  out.selected = await page.locator(".step-list input:checked").evaluateAll((all) => all.map((i) => i.value));
  out.listTop = await page.evaluate(() => document.querySelector("#step-list").getBoundingClientRect().top);
  out.splitTags = await page.locator(".step-item", { has: step("dat_split") }).locator(".tag").allTextContents();
  out.missingIcon = await page.locator(".step-item", { has: step("dat_split") }).locator(".tag-missing").first()
    .evaluate((e) => getComputedStyle(e, "::before").maskImage);
  out.webpTags = await page.locator(".step-item", { has: step("convert_webp") }).locator(".tag").allTextContents();
  await page.click("#btn-preset-pipeline");
  out.leftOut = await page.textContent(".toast");

  // 3. Run and undo in the panel.
  await page.click("#btn-preset-none");
  await step("convert_webp").check();
  await page.click("label.seg-danger");
  await page.click("#btn-run");
  await page.click("#btn-confirm-ok");
  await page.waitForSelector("#btn-job-undo");
  out.note = await page.textContent("#job-trash");
  // The log is drawn in the next frame: on a slow computer, the button comes before it.
  await page.waitForFunction(() => document.querySelector("#log-output").textContent.includes("Run completed"), null, { timeout: 5000 })
    .catch(() => {});
  out.log = await page.textContent("#log-output");
  // The screen shows that the folder made by the run exists, without a reload of the page.
  const logs = page.locator("#path-list > *", { hasText: "Logs" }).locator(".dot");
  await page.waitForFunction((d) => d.classList.contains("dot-ok"), await logs.elementHandle(), { timeout: 3000 })
    .catch(() => {});
  out.logsDot = await logs.getAttribute("class");
  out.stillSelected = await page.locator(".step-list input:checked").evaluateAll((all) => all.map((i) => i.value));
  // The preview offers the pictures as they are now (.webp), not those from before the run.
  await page.waitForFunction(() => [...document.querySelectorAll("#pv-image option")].some((o) => /\.webp$/.test(o.value)), null, { timeout: 3000 })
    .catch(() => problems.push("the list of the preview is old after the run"));
  await page.click("#btn-job-undo");
  await page.waitForSelector("#btn-job-undo", { state: "detached" });
  out.after = await page.textContent("#job-trash");

  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exitCode = problems.length ? 1 : 0;
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
