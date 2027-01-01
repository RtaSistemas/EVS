// Folder and file picker in the settings (UX report): file, new folder, hidden items.
// Use: node picker_check.js <url> <folder with a.dat and .hidden>
const { chromium } = require("playwright");

(async () => {
  const [url, root] = process.argv.slice(2);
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
  page.on("dialog", (d) => d.accept(d.type() === "prompt" ? "New folder" : undefined));
  // The first list (the home folder, when it opens) is slow: it comes AFTER the list that
  // the user asked for with a typed path. The screen must stay on the typed folder.
  let firstListing = true;
  let slow = 0;
  await page.route("**/api/fs/dirs**", async (route) => {
    if (firstListing) { firstListing = false; await new Promise((r) => setTimeout(r, 1500)); }
    if (slow) await new Promise((r) => setTimeout(r, slow));
    await route.continue();
  });
  await page.goto(url);
  await page.waitForSelector(".step-list input");
  await page.click("#btn-settings-open");
  await page.click('.nav-item:has-text("Folders")');

  // File: the field dat_file opens the file picker, and a click on the file selects it.
  await page.click('button[aria-label="Select a file for paths.dat_file"]');
  await page.waitForSelector("#picker-overlay:not(.hidden)");
  out.title = await page.textContent("#picker-title");
  out.chooseHidden = await page.locator("#btn-picker-choose").evaluate((b) => b.classList.contains("hidden"));
  await page.fill("#picker-goto", root);
  await page.press("#picker-goto", "Enter");
  await page.waitForSelector(".picker-file");
  await page.waitForTimeout(2000);  // the late answer comes here
  out.stayed = (await page.textContent("#picker-path")) === root && (await page.locator(".picker-file").count()) === 1;
  out.hiddenBefore = await page.locator(".picker-dir", { hasText: ".hidden" }).count();
  await page.check("#picker-hidden");
  await page.waitForSelector('.picker-dir:has-text(".hidden")');
  out.hiddenAfter = await page.locator(".picker-dir", { hasText: ".hidden" }).count();
  await page.uncheck("#picker-hidden");
  await page.click('.picker-file:has-text("a.dat")');
  out.datValue = await page.inputValue("#cfg-paths-dat_file");

  // Folder: the field images opens the folder picker, makes a new folder, and selects it.
  // The first list comes between the text and Enter: the typed text must stay.
  slow = 700;
  await page.click('button[aria-label="Select a folder for paths.images"]');
  await page.waitForSelector("#picker-overlay:not(.hidden)");
  out.folderTitle = await page.textContent("#picker-title");
  out.mkdirVisible = await page.isVisible("#btn-picker-mkdir");
  out.shortcuts = await page.locator("#picker-shortcuts button").count();
  const listed = page.waitForResponse((r) => r.url().includes("/api/fs/dirs"));
  await page.fill("#picker-goto", root);
  await listed;
  await page.waitForSelector("#btn-picker-choose:not([disabled])");
  out.typedKept = (await page.inputValue("#picker-goto")) === root;
  // Slow list and an immediate click: the new folder must be made in the typed folder.
  slow = 700;
  await page.fill("#picker-goto", root);
  await page.press("#picker-goto", "Enter");
  await page.click("#btn-picker-mkdir");
  slow = 0;
  await page.waitForFunction((r) => document.querySelector("#picker-path").textContent === `${r}/New folder`, root);
  await page.click("#btn-picker-choose");
  out.imagesValue = await page.inputValue("#cfg-paths-images");
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
