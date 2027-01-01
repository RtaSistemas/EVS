// Events of the server after the connection closes fully (EventSource CLOSED).
// "token": the panel on the network started again with a different token; /api/events and /api/info give 401.
// "down":  the server gives an error (503) for some time, and then it is back.
// Use: node reconnect_check.js <url> <token|down> [width height]
const { chromium } = require("playwright");

(async () => {
  const [url, mode, w, h] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: Number(w) || 1366, height: Number(h) || 768 } });
  // The console shows the simulated refusals as network errors.
  const expected = /status of (401|503)|EventSource's response has a MIME type/;
  page.on("console", (m) => { if (m.type() === "error" && !expected.test(m.text())) problems.push(`console: ${m.text()}`); });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) =>
    console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`)));
  const status = mode === "token" ? 401 : 503;
  let eventTries = 0;
  const refuse = (route) => {
    eventTries += 1;
    return route.fulfill({ status, contentType: "application/json",
                           body: JSON.stringify({ detail: "refused" }) });
  };
  let loaded = false;  // the first read of /api/info (when the page opens) is good
  const refuseInfo = (route) => (loaded ? route.fulfill({ status, contentType: "application/json",
                                                          body: JSON.stringify({ detail: "refused" }) })
                                        : route.continue());
  await page.route("**/api/events?*", refuse);
  // The refusal closes the EventSource fully (readyState CLOSED), as when the server
  // starts again. Only the events: the page loads; /api/info refuses after that.
  await page.route("**/api/info", refuseInfo);
  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  loaded = true;
  await page.waitForTimeout(8000);
  out.badgeWhileRefused = (await page.textContent("#server-status")).trim();
  const banner = await page.$("#session-alert");
  out.bannerVisible = banner ? await banner.isVisible() : false;
  out.bannerText = banner ? (await banner.textContent()).trim() : "";
  out.triesWhileRefused = eventTries;

  // The server is back (or the user opened the new address in a different tab: same cookie).
  await page.unroute("**/api/events?*", refuse);
  await page.unroute("**/api/info", refuseInfo);
  try {
    await page.waitForFunction(
      () => /Connected/.test(document.querySelector("#server-status").textContent), null, { timeout: 20000 });
  } catch { /* it stays OFFLINE: the report shows it */ }
  out.badgeAfter = (await page.textContent("#server-status")).trim();
  out.bannerVisibleAfter = banner ? await banner.isVisible() : false;
  out.problems = problems;
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.log(JSON.stringify({ problems: [`script: ${e.message}`] })); process.exit(0); });
