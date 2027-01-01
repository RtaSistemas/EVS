// Corrections of the interface (audit 3): errors without a field, 409 conflict,
// incomplete JSON, double clicks, general error of the run, focus in the dialogs,
// a command in progress, and isolated reports.
// Use: node fixes_check.js <url> <settings|panel|focus|reports> [width height]
const { chromium } = require("playwright");

(async () => {
  const [url, mode, w, h] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: Number(w) || 1366, height: Number(h) || 768 } });
  // The console shows the expected refusals (409, 422, 404 of a report) as network errors.
  const expected = /status of (409|422|404)/;
  page.on("console", (m) => { if (m.type() === "error" && !expected.test(m.text())) problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) =>
    console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`)));
  const dialogs = [];
  page.on("dialog", (d) => { dialogs.push(d.message()); d.accept(); });
  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.waitForTimeout(500);

  if (mode === "settings") {
    await page.click("#btn-settings-open");
    await page.waitForFunction(() => /^Version \d+ /.test(document.querySelector("#settings-where").textContent));

    // 1 and 2: error without a field (banner), error of a group, and error below a JSON field.
    await page.route("**/api/settings", (route) => {
      if (route.request().method() !== "POST") return route.continue();
      return route.fulfill({ status: 422, contentType: "application/json", body: JSON.stringify({ errors: [
        { field: "(config)", message: "full configuration refused" },
        { field: "imaging", message: "group imaging refused" },
        { field: "imaging.presets.mine", message: "unknown operation in the preset" },
      ] }) });
    });
    await page.click('.nav-item:has-text("Folders")');
    await page.fill("#cfg-paths-images", "/srv/other-folder");
    await page.press("#cfg-paths-images", "Tab");
    await page.click("#btn-settings-save");
    await page.waitForSelector(".cfg-banner");
    out.banner = await page.textContent(".cfg-banner");
    out.sectionAfter422 = await page.evaluate(() => cfgState.section);
    await page.evaluate(() => { cfgState.section = "imaging"; renderSettings(); });
    out.imagingErrors = await page.$$eval("#settings-body .cfg-error", (l) => l.map((x) => x.textContent));
    out.bannerInImaging = await page.textContent(".cfg-banner");
    await page.unroute("**/api/settings");

    // 6: incomplete JSON stays; the screen still has changes.
    await page.click("#btn-settings-discard");
    await page.fill("#cfg-imaging-presets", '{"meu": [');
    await page.press("#cfg-imaging-presets", "Tab");
    await page.waitForTimeout(100);
    out.draftKept = await page.inputValue("#cfg-imaging-presets");
    out.draftError = await page.textContent("#settings-body .cfg-error");
    out.draftDirty = await page.isVisible("#settings-dirty");
    out.draftSaveEnabled = await page.isEnabled("#btn-settings-save");
    await page.evaluate(() => { cfgState.section = "paths"; renderSettings(); cfgState.section = "imaging"; renderSettings(); });
    out.draftAfterRedraw = await page.inputValue("#cfg-imaging-presets");
    dialogs.length = 0;
    await page.click("#btn-settings-close");  // confirms "discard?" (accepted)
    out.closeAsked = dialogs.length === 1;
    await page.click("#btn-settings-open");
    await page.waitForFunction(() => /^Version \d+ /.test(document.querySelector("#settings-where").textContent));

    // 5: 409 (a different tab saved): read again, keep the changes of the user, the second save is good.
    await page.evaluate(() => { cfgState.section = "videos"; renderSettings(); });
    await page.fill("#cfg-videos-crf", "21");
    await page.press("#cfg-videos-crf", "Tab");
    await page.evaluate(async () => {
      const cur = await (await fetch("/api/settings")).json();
      const values = structuredClone(cur.values);
      values.global = { ...(values.global || {}), logging_level: "DEBUG" };
      const r = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ values, expected: cur.revision }) });
      if (!r.ok) throw new Error(`other tab: ${r.status}`);
    });
    await page.click("#btn-settings-save");
    await page.waitForFunction(() => /examine them/.test(document.querySelector("#toast").textContent));
    out.conflictToast = await page.textContent("#toast");
    out.keptAfterConflict = await page.inputValue("#cfg-videos-crf");
    await page.click("#btn-settings-save");
    await page.waitForFunction(() => /is saved/.test(document.querySelector("#toast").textContent));
    out.secondSave = await page.textContent("#toast");
    out.mergedLogLevel = await page.evaluate(async () =>
      ((await (await fetch("/api/settings")).json()).values.global || {}).logging_level);

    // 7: a double click on "restore" saves one version only.
    const before = await page.evaluate(async () => (await (await fetch("/api/settings/history")).json()).revisions.length);
    await page.click('.nav-item:has-text("History")');
    await page.waitForSelector('.cfg-rev button:has-text("restore")');
    await page.locator('.cfg-rev button:has-text("restore")').first().dblclick();
    await page.waitForTimeout(1500);
    out.restoreAdded = await page.evaluate(async (b) =>
      (await (await fetch("/api/settings/history")).json()).revisions.length - b, before);
  }

  if (mode === "panel") {
    // 10: a refusal (409) does not erase the log of the last run.
    await page.locator('input[name="mode"][value="dry-run"]').check({ force: true });
    await page.click("#btn-preset-none");
    await page.locator('#step-list input[value="compare_folders"]').check({ force: true });
    await page.click("#btn-run");
    await page.waitForSelector("#job-badge.badge-ok, #job-badge.badge-error", { timeout: 20000 });
    await page.waitForTimeout(300);
    const linesBefore = await page.locator("#log-output > *").count();
    await page.route("**/api/run", (route) => route.fulfill({ status: 409, contentType: "application/json",
      body: JSON.stringify({ detail: "Wait until the installation of tools stops." }) }));
    await page.click("#btn-run");
    await page.waitForTimeout(500);
    out.logKept = linesBefore > 0 && (await page.locator("#log-output > *").count()) >= linesBefore;
    await page.unroute("**/api/run");

    // 10: when a command is in progress, Run is off.
    await page.evaluate(() => { cmdState.running = true; refreshCommandButton(); refreshRunButton(); });
    out.runDisabledWhileCommand = await page.isDisabled("#btn-run");
    await page.evaluate(() => { cmdState.running = false; refreshRunButton(); });
    out.runEnabledAfter = await page.isEnabled("#btn-run");

    // 12: to open the dialog of a command in progress again does not erase the log or the form.
    await page.click("#nav-catalog");
    await page.click("#btn-cat-scan");
    await page.fill("#cmd-path", "/srv/roms-that-run");
    await page.evaluate(() => { cmdState.running = true; refreshCommandButton(); $("#cmd-log").textContent = "live line\n"; });
    await page.click("#btn-cmd-close");
    await page.click("#btn-cat-scan");
    out.cmdLog = await page.textContent("#cmd-log");
    out.cmdPath = await page.inputValue("#cmd-path");
    await page.click("#btn-cmd-close");
    await page.click("#btn-dats-fetch");  // a different command while this one runs: it shows the one in progress
    out.cmdTitleOther = await page.textContent("#cmd-title");
    await page.evaluate(() => { cmdState.running = false; refreshCommandButton(); refreshRunButton(); });
    await page.click("#btn-cmd-close");

    // 8: a double click on Install sends one request only.
    let installs = 0;
    await page.route("**/api/tools/run", async (route) => {
      installs += 1;
      await new Promise((r) => setTimeout(r, 400));
      await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ job: { id: "x" } }) });
    });
    await page.click("#nav-system");
    await page.click("#btn-tools-open");
    await page.waitForSelector("#tools-rows tr");
    await page.evaluate(() => {
      toolsState.plan = { action: "install", prefix: "user", latest: false, needsPassword: false,
        plans: [{ tool: "chdman", up_to_date: false }] };
      updateToolsPrimary();
    });
    await page.dblclick("#btn-tools-install");
    await page.waitForTimeout(800);
    out.installPosts = installs;
    await page.evaluate(() => { toolsState.busy = false; updateToolsPrimary(); refreshRunButton(); });
    await page.click("#btn-tools-close");
    await page.click("#nav-run");

    // 9: a run that fails fully (lock of the library) shows the reason.
    await page.locator('input[name="mode"][value="normal"]').check({ force: true });
    await page.click("#btn-run");
    await page.waitForSelector("#confirm-overlay:not(.hidden), #missing-overlay:not(.hidden)");
    if (await page.isVisible("#missing-overlay")) await page.click("#btn-missing-run");
    await page.click("#btn-confirm-ok");
    await page.waitForSelector("#job-badge.badge-error", { timeout: 20000 });
    await page.waitForTimeout(300);
    out.jobError = (await page.textContent("#job-error").catch(() => "")) || "";
    out.jobErrorVisible = await page.isVisible("#job-error").catch(() => false);
  }

  if (mode === "focus") {
    const inside = (sel) => page.evaluate((s) => document.querySelector(s).contains(document.activeElement), sel);
    // Folder picker: it takes the focus, Esc closes only the picker, and the focus goes back to its button.
    await page.click("#btn-settings-open");
    await page.click('.nav-item:has-text("Folders")');
    const opener = 'button[aria-label="Select a folder for paths.images"]';
    await page.focus(opener);
    await page.keyboard.press("Enter");
    await page.waitForSelector("#picker-overlay:not(.hidden) .picker-dir");
    await page.waitForTimeout(300);
    out.pickerFocusInside = await inside("#picker-overlay");
    for (let i = 0; i < 40; i += 1) await page.keyboard.press("Tab");
    out.pickerTabInside = await inside("#picker-overlay");
    await page.keyboard.press("Shift+Tab");
    out.pickerShiftTabInside = await inside("#picker-overlay");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(100);
    out.pickerClosed = await page.evaluate(() => document.querySelector("#picker-overlay").classList.contains("hidden"));
    out.settingsStillOpen = await page.evaluate(() => !document.querySelector("#settings-overlay").classList.contains("hidden"));
    out.pickerFocusBack = await page.evaluate((s) => document.activeElement === document.querySelector(s), opener);
    // A selection on the screen: the focus goes back to the field (the button was drawn again).
    await page.click(opener);
    await page.waitForSelector("#picker-overlay:not(.hidden) .picker-dir");
    await page.click("#btn-picker-choose");
    await page.waitForTimeout(100);
    out.chooseFocus = await page.evaluate(() => document.activeElement && document.activeElement.closest("#settings-body") !== null);
    // In the settings, Tab stays in the dialog.
    for (let i = 0; i < 80; i += 1) await page.keyboard.press("Tab");
    out.settingsTabInside = await inside("#settings-overlay");
    if (await page.isEnabled("#btn-settings-discard")) await page.click("#btn-settings-discard");
    await page.keyboard.press("Escape");
    await page.waitForSelector("#settings-overlay.hidden", { state: "attached" });

    // Tools are missing: Back gives the focus to the Run button; Tab stays in the dialog.
    await page.click("#btn-preset-none");
    await page.locator('#step-list input[value="compare_folders"]').check({ force: true });
    await page.focus("#btn-run");
    await page.evaluate(() => openMissing(buildPayload(), [{ label: "X", missing_tools: [{ id: "chdman", label: "chdman" }] }]));
    for (let i = 0; i < 7; i += 1) await page.keyboard.press("Tab");
    out.missingTabInside = await inside("#missing-overlay");
    await page.click("#btn-missing-back");
    out.missingFocusBack = await page.evaluate(() => document.activeElement === document.querySelector("#btn-run"));
  }

  if (mode === "reports") {
    for (const name of ["audit_report.html", "triage-test.html", "evil.html"]) {
      const p = await browser.newPage({ viewport: { width: Number(w) || 1366, height: Number(h) || 768 } });
      const msgs = [];
      p.on("console", (m) => msgs.push(m.text()));
      p.on("dialog", (d) => { msgs.push(`dialog ${d.message()}`); d.accept(); });
      const resp = await p.goto(`${url}api/reports/${name}`);
      await p.waitForTimeout(500);
      out[name] = {
        status: resp.status(),
        title: await p.title(),
        background: await p.evaluate(() => getComputedStyle(document.body).backgroundColor),
        images: await p.$$eval("img", (l) => l.map((i) => i.naturalWidth)),
        refused: msgs.filter((m) => /Refused|CSP|Blocked/i.test(m)),
        dialogs: msgs.filter((m) => m.startsWith("dialog")),
      };
      await p.close();
    }
    out.jsStatus = (await page.request.get(`${url}api/reports/evil.js`)).status();
  }

  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
