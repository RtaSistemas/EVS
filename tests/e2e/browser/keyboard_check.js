// What axe-core does not see: go through the full panel with Tab only (clear name, visible focus,
// not covered), and check the use with a screen reader and a zoom of 200% and 400%.
// Use: node keyboard_check.js <url>
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
  const problems = [];
  const browser = await chromium.launch();
  const page = await (await browser.newContext({
    viewport: { width: 1366, height: 768 }, reducedMotion: "reduce",
  })).newPage();
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.waitForSelector(".path-row .dot", { state: "attached" });
  await page.waitForTimeout(800);

  // 1. Tab through all of it, in each area.
  let stops = 0;
  for (const area of ["images", "catalog", "results", "system", "run"]) {
  await page.click(`#nav-${area}`);
  await page.evaluate(() => { document.activeElement.blur(); document.querySelectorAll("[data-tab-seen]").forEach((n) => delete n.dataset.tabSeen); });
  for (let i = 0; i < 200; i += 1) {
    await page.keyboard.press("Tab");
    const at = await page.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body) return null;
      const first = e.dataset.tabSeen === "1";
      e.dataset.tabSeen = "1";
      const label = e.labels && e.labels.length ? e.labels[0].textContent : "";
      const name = (e.getAttribute("aria-label") || label || e.textContent || e.title || "").trim();
      // The focus can be drawn on the visible sibling (hidden radio button of the mode selector).
      const shown = e.matches(".seg input") ? e.nextElementSibling : e;
      const r = shown.getBoundingClientRect();
      const s = getComputedStyle(shown);
      const ring = (s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== "none";
      const spots = [[r.left + 3, r.top + 3], [r.right - 3, r.bottom - 3], [(r.left + r.right) / 2, (r.top + r.bottom) / 2]];
      const covered = !spots.some(([x, y]) => {
        const top = document.elementFromPoint(x, y);
        return top && (shown.contains(top) || top.contains(shown) || (e.labels && [...e.labels].some((l) => l.contains(top))));
      });
      return { first, id: e.id || e.value || e.className || e.tagName, name, ring, covered };
    });
    if (!at || at.first) break;
    stops += 1;
    if (!/\p{L}{2,}/u.test(at.name)) problems.push(`no clear name: ${at.id} ("${at.name}")`);
    if (!at.ring) problems.push(`focus not visible: ${at.id}`);
    if (at.covered) problems.push(`focus covered: ${at.id}`);
  }
  }

  // 2. Screen reader: headings to navigate, silent log, progress and end announced.
  const headings = await page.locator("h2").count();
  if (headings < 10) problems.push(`only ${headings} h2 headings`);
  if (await page.locator("#log-output[aria-live=polite]").count()) problems.push("the log announces each line");
  await page.click("#btn-preset-none");
  await page.check('.step-list input[value="compare_folders"]');
  await page.click("#btn-run");
  await page.waitForFunction(() => /Completed|error/.test(document.querySelector("#job-badge").textContent));
  const bar = page.getByRole("progressbar");
  if (await bar.count() !== 1) problems.push("no progressbar");
  else if (await bar.getAttribute("aria-valuenow") !== "100") problems.push("the progressbar did not get to 100");
  await page.waitForFunction(() => /completed|error/i.test(document.querySelector("#announce").textContent + document.querySelector("#announce-error").textContent), null, { timeout: 3000 })
    .catch(() => problems.push("the end was not announced"));
  if (await page.locator('.tl-icon[role="img"][aria-label]').count() !== 1) problems.push("the status of the step has no name");

  // 3. An error does not go away by itself.
  await page.evaluate(() => toast("Intentional failure", true));
  await page.waitForTimeout(7000);
  if (!await page.isVisible("#toast")) problems.push("the error message went away by itself");
  else {
    await page.click("#toast button");
    if (await page.isVisible("#toast")) problems.push("the error message does not close");
  }

  // 4. Zoom of 200% and 400% on a screen of 1366: nothing goes out on the right.
  for (const width of [683, 342]) {
    await page.setViewportSize({ width, height: width === 683 ? 384 : 192 });
    for (const [area, open] of [["run", null], ["images", null], ["results", null], ["run", "#btn-settings-open"],
      ["system", "#btn-tools-open"], ["catalog", "#btn-cat-scan"]]) {
      await page.click(`#nav-${area}`);
      if (open) await page.click(open);
      await page.waitForTimeout(300);
      // A long path that cannot be divided (the one of the computer changes).
      await page.evaluate(() => { document.querySelector("#prefix-user-path").textContent = "/home/" + "x".repeat(60); });
      const wide = await page.evaluate(() => [...document.querySelectorAll("body, .overlay:not(.hidden) .modal")]
        .filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => `${e.id || e.className} ${e.scrollWidth}>${e.clientWidth}`));
      if (wide.length) problems.push(`${width}px ${open || area}: ${wide.join(", ")}`);
      if (open) {
        const reachable = await page.evaluate(() => {
          const m = document.querySelector(".overlay:not(.hidden) .modal");
          const last = [...m.querySelectorAll("button")].filter((b) => b.offsetParent).pop();
          last.scrollIntoView({ block: "center" });
          const r = last.getBoundingClientRect();
          return r.top >= 0 && r.bottom <= innerHeight + 1;
        });
        if (!reachable) problems.push(`${width}px ${open}: the last button is not visible`);
        await page.keyboard.press("Escape");
      }
    }
  }
  await browser.close();
  console.log(JSON.stringify({ stops, problems }));
  process.exitCode = problems.length ? 1 : 0;
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
