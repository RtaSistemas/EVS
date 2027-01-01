// Sequence and favorites: order with the buttons and the mouse, save, reload, replace, delete.
// Use: node favorites_check.js <url>
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
  const problems = [];
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  // 400 and 409: the refusals that this script causes (no name, a name that exists).
  page.on("console", (m) => { if (m.type() === "error" && !/40[049]/.test(m.text())) problems.push(m.text()); });
  const order = () => page.locator("#seq-list .seq-item").evaluateAll((all) => all.map((n) => n.dataset.id).join(" "));
  const expect = async (what, got, want) => { if (got !== want) problems.push(`${what}: "${got}" and not "${want}"`); };
  const pick = (id) => page.locator(`#step-list input[value="${id}"]`).check();
  const warnings = () => page.locator("#seq-warnings li").count();
  const save = async (name) => {
    await page.click("#btn-fav-save");
    await page.fill("#fav-name", name);
    await page.keyboard.press("Enter");
  };

  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.click("#btn-preset-none");
  // Selected out of sequence: they get the recommended sequence, with no warning.
  for (const id of ["convert_webp", "organize_images", "upscale_images"]) await pick(id);
  await expect("recommended", await order(), "organize_images upscale_images convert_webp");
  if (await warnings()) problems.push("warning in the recommended sequence");
  if (await page.locator("#btn-seq-reset").isVisible()) problems.push("the button of the recommended sequence is not necessary");

  // Keyboard: move the first step down two times; the focus stays on the step.
  await page.focus('[data-id="organize_images"] .seq-down');
  await page.keyboard.press("Enter");
  await expect("down", await order(), "upscale_images organize_images convert_webp");
  await page.keyboard.press("Enter");
  await expect("down again", await order(), "upscale_images convert_webp organize_images");
  await expect("focus", await page.evaluate(() => document.activeElement.getAttribute("aria-label")), "Move up Organize pictures");
  if (await warnings() !== 2) problems.push(`sequence warnings: ${await warnings()}`);
  // Mouse: move the second step above the first step.
  await page.dragAndDrop('[data-id="convert_webp"]', '[data-id="upscale_images"]', { targetPosition: { x: 60, y: 3 } });
  await expect("moved with the mouse", await order(), "convert_webp upscale_images organize_images");
  // With a manual sequence, a new step goes to the end.
  await pick("dat_split");
  await expect("new step at the end", await order(), "convert_webp upscale_images organize_images dat_split");
  await page.click('[data-id="dat_split"] .seq-remove');
  if (await page.locator('#step-list input[value="dat_split"]').isChecked()) problems.push("the removed step is still selected");

  // Save, with the options.
  await page.locator('input[name="mode"][value="audit"]').check({ force: true });
  await page.fill("#opt-threads", "2");
  await page.selectOption("#opt-errors", "continue");
  await save("Night");
  await page.waitForFunction(() => document.querySelector("#fav-select").value === "Night");
  await save("Other");
  await page.waitForFunction(() => document.querySelector("#fav-select").value === "Other");
  // A change on the screen tells that it is different from the favorite.
  await page.click("#btn-seq-reset");
  await page.locator('input[name="mode"][value="dry-run"]').check({ force: true });
  if (!/Changed/.test(await page.textContent("#fav-status"))) problems.push("the screen does not tell the change");
  // A different favorite loads all that was saved, also after a reload of the page.
  await page.reload();
  await page.waitForSelector("#seq-list .seq-item");
  await page.selectOption("#fav-select", "Night");
  await expect("loaded", await order(), "convert_webp upscale_images organize_images");
  const options = () => page.evaluate(() => [document.querySelector("input[name=mode]:checked").value,
    document.querySelector("#opt-threads").value, document.querySelector("#opt-errors").value].join(" "));
  await expect("options", await options(), "audit 2 continue");
  if (await page.textContent("#fav-status")) problems.push("the screen tells that a new loaded favorite is changed");

  // A name that exists (with different capital letters): it asks before it replaces; Esc saves nothing.
  await page.click("#btn-fav-save");
  await page.fill("#fav-name", "other");
  await page.click("#btn-fav-ok");
  await page.waitForFunction(() => document.querySelector("#btn-fav-ok").textContent === "Replace");
  await page.keyboard.press("Escape");
  await expect("focus after Esc", await page.evaluate(() => document.activeElement.id), "btn-fav-save");
  // No name: refused, with the reason.
  await save("   ");
  await page.waitForFunction(() => /name/.test(document.querySelector("#fav-error").textContent));
  await page.keyboard.press("Escape");

  await page.selectOption("#fav-select", "Other");
  await page.click("#btn-fav-delete");
  await page.click("#btn-favdel-ok");
  await page.waitForFunction(() => document.querySelectorAll("#fav-select option").length === 2);

  // It runs in the selected sequence.
  await page.selectOption("#fav-select", "Night");
  await page.click("#btn-run");
  await page.waitForFunction(() => document.querySelectorAll("#missing-overlay:not(.hidden), #timeline li").length > 0);
  const go = page.locator("#missing-overlay:not(.hidden) #btn-missing-run");  // without upscayl
  if (await go.count()) await go.click();
  await page.waitForFunction(() => /Completed|error/.test(document.querySelector("#job-badge").textContent), null, { timeout: 30000 });
  const ran = await page.evaluate(async () => (await (await fetch("/api/status")).json()).job.steps.map((s) => s.id).join(" "));
  await expect("run", ran, "convert_webp upscale_images organize_images");

  await browser.close();
  console.log(JSON.stringify({ problems }));
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e).slice(0, 800)] })); process.exit(1); });
