// Accessibility (WCAG 2.2, levels A and AA) of each screen and window of the panel, with axe-core.
// Use: node a11y_check.js <url>   (needs the Node packages "playwright" and "axe-core")
const { chromium } = require("playwright");
const axe = require("axe-core").source;

const RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];

(async () => {
  const url = process.argv[2];
  const problems = [];
  const screens = [];
  const seen = new Set();
  const browser = await chromium.launch();
  const page = await (await browser.newContext({
    viewport: { width: 1366, height: 768 }, reducedMotion: "reduce", bypassCSP: true,
  })).newPage();
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));

  const check = async (screen) => {
    await page.waitForTimeout(400);  // end of the color transitions
    const found = await page.evaluate(async (tags) => {
      const { violations } = await window.axe.run(document, { runOnly: tags });
      return violations.flatMap((v) => v.nodes.map((n) => {
        const d = (n.any[0] && n.any[0].data) || {};
        const colors = d.contrastRatio ? ` (${d.fgColor} em ${d.bgColor}: ${d.contrastRatio})` : "";
        return `${v.id}: ${n.target.join(" ")}${colors}`;
      }));
    }, RULES);
    screens.push(screen);
    for (const f of found) {
      if (!seen.has(f)) problems.push(`${screen}: ${f}`);  // each failure one time, on its first screen
      seen.add(f);
    }
  };
  const dialog = async (name, button, overlay) => {
    await page.click(button);
    await page.waitForSelector(`${overlay}:not(.hidden)`);
    await check(name);
    await page.keyboard.press("Escape");
    await page.waitForSelector(overlay, { state: "hidden" });
  };

  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.waitForSelector(".path-row .dot", { state: "attached" });
  await page.evaluate(axe);
  const everyArea = async (theme) => {
    for (const area of ["images", "catalog", "results", "system", "run"]) {
      await page.click(`#nav-${area}`);
      await check(`${area} (${theme})`);
    }
  };
  await everyArea("dark");
  await page.click("#btn-theme");
  await everyArea("light");

  await page.click("#nav-system");

  await page.click("#btn-env");
  await page.waitForSelector(".tool-row", { timeout: 30000 });
  await check("checked tools");
  await page.click("#nav-run");

  await page.click("#btn-preset-none");
  await page.check('.step-list input[value="compare_folders"]');
  await page.click("#btn-run");
  await page.waitForFunction(() => /Completed|error/.test(document.querySelector("#job-badge").textContent), null, { timeout: 30000 });
  await check("end of a simulation (light)");
  await page.click("#btn-theme");
  await check("end of a simulation");

  await dialog("save a favorite", "#btn-fav-save", "#fav-overlay");
  await page.click("#nav-system");
  await dialog("tools", "#btn-tools-open", "#tools-overlay");
  await page.click("#nav-catalog");
  await dialog("import a DAT", "#btn-cat-dat", "#cmd-overlay");
  await dialog("scan", "#btn-cat-scan", "#cmd-overlay");
  await dialog("download DATs", "#btn-dats-fetch", "#cmd-overlay");
  await page.click("#nav-images");
  await dialog("benchmark", "#btn-bench-open", "#cmd-overlay");

  await page.click("#btn-settings-open");
  await page.waitForSelector("#settings-nav button");
  const sections = page.locator("#settings-nav button");
  for (let i = 0; i < await sections.count(); i += 1) {
    await sections.nth(i).click();
    await check(`settings: ${(await sections.nth(i).textContent()).trim()}`);
  }
  await page.click('.nav-item:has-text("Folders")');
  await dialog("picker", 'button[aria-label="Select a file for paths.dat_file"]', "#picker-overlay");

  await browser.close();
  console.log(JSON.stringify({ screens, problems }));
  process.exitCode = problems.length ? 1 : 0;  // exit() would cut a long output
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
