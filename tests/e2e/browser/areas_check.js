// The areas of the panel: change, go back, light theme, text size, one primary button in each area.
// Use: node areas_check.js <url>
const { chromium } = require("playwright");

const AREAS = ["run", "images", "catalog", "results", "system"];

(async () => {
  const url = process.argv[2];
  const problems = [];
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  page.setDefaultTimeout(5000);
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');

  const look = (area) => page.evaluate((a) => {
    const bad = [];
    const views = [...document.querySelectorAll(".view")].filter((v) => v.offsetParent).map((v) => v.id);
    if (views.join() !== `view-${a}`) bad.push(`visible: ${views}`);
    const here = [...document.querySelectorAll('#nav a[aria-current="page"]')].map((n) => n.id).join();
    if (here !== `nav-${a}`) bad.push(`marked in the menu: ${here}`);
    const main = [...document.querySelectorAll(".view .btn-primary")].filter((b) => b.offsetParent);
    if (main.length > 1) bad.push(`${main.length} primary buttons`);
    for (const e of document.querySelectorAll("#app *")) {
      if (!e.offsetParent || ![...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) continue;
      const s = getComputedStyle(e);
      if (parseFloat(s.fontSize) < 13) bad.push(`text of ${s.fontSize}: ${e.id || e.className || e.tagName}`);
      if (s.textTransform === "uppercase") bad.push(`capital letters: ${e.id || e.className || e.tagName}`);
    }
    if (document.documentElement.scrollWidth > innerWidth) bad.push(`wider than the screen: ${document.documentElement.scrollWidth}`);
    return [...new Set(bad)];
  }, area);

  for (const width of [1920, 1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    for (const area of AREAS) {
      await page.click(`#nav-${area}`);
      for (const b of await look(area)) problems.push(`${width}px ${area}: ${b}`);
    }
  }
  // Back button of the browser, and a direct address.
  await page.goBack();
  await page.waitForTimeout(200);
  for (const b of await look("results")) problems.push(`back: ${b}`);
  await page.reload();
  for (const b of await look("results")) problems.push(`reload: ${b}`);

  // The run button is visible without a scroll, in PC windows.
  await page.click("#nav-run");
  for (const [width, height] of [[1366, 768], [1024, 700], [1920, 1080]]) {
    await page.setViewportSize({ width, height });
    const r = await page.locator("#btn-run").boundingBox();
    if (r.y + r.height > height) problems.push(`${width}x${height}: the run button is out of the screen`);
  }

  // An error stays on the screen until it is closed: it must not cover the menu.
  for (const width of [1366, 1024, 700]) {
    await page.setViewportSize({ width, height: 768 });
    await page.evaluate(() => toast("This failure is intentional, and its text is long so that it uses the full width", true));
    // The height of the header is measured in the frame after the change of size.
    await page.evaluate(() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok))));
    const over = await page.evaluate(() => {
      const t = document.querySelector("#toast").getBoundingClientRect();
      return [...document.querySelectorAll("#header a, #header button")].filter((n) => {
        const r = n.getBoundingClientRect();
        return r.left < t.right && r.right > t.left && r.top < t.bottom && r.bottom > t.top;
      }).map((n) => n.id);
    });
    if (over.length) problems.push(`${width}px: the message covers ${over}`);
    await page.click("#btn-toast-close");
  }

  // During a run: it is visible in all the areas.
  await page.evaluate(() => { state.running = true; state.job = { id: "x", status: "running", mode: "dry-run", steps: [
    { id: "a", label: "A", state: "done", stats: {} }, { id: "b", label: "B", state: "running", stats: {} }] }; renderJob(); });
  await page.click("#nav-images");
  if (!/50\s?%/.test(await page.textContent("#nav-run"))) problems.push("the menu does not show the progress");

  // Light theme: it changes, and it stays after a reload.
  const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const dark = await background();
  await page.click("#btn-theme");
  const light = await background();
  if (light === dark) problems.push("the theme did not change");
  await page.reload();
  if (await background() !== light) problems.push("the theme was not kept");

  await browser.close();
  console.log(JSON.stringify({ problems }));
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e).slice(0, 500)] })); process.exit(1); });
