// Eventos do servidor depois que a conexão fecha de vez (EventSource CLOSED).
// "token": o painel na rede reiniciou com outro token; /api/events e /api/info dão 401.
// "down":  o servidor responde erro (503) por um tempo e depois volta.
// Uso: node reconnect_check.js <url> <token|down> [largura altura]
const { chromium } = require("playwright");

(async () => {
  const [url, mode, w, h] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: Number(w) || 1366, height: Number(h) || 768 } });
  // As recusas simuladas aparecem como erro de rede no console.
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
                           body: JSON.stringify({ detail: "recusado" }) });
  };
  let loaded = false;  // a primeira leitura de /api/info (ao abrir) passa
  const refuseInfo = (route) => (loaded ? route.fulfill({ status, contentType: "application/json",
                                                          body: JSON.stringify({ detail: "recusado" }) })
                                        : route.continue());
  await page.route("**/api/events?*", refuse);
  // A recusa fecha o EventSource de vez (readyState CLOSED), como depois de o servidor
  // reiniciar. Só os eventos: a página carrega; /api/info recusa depois de abrir.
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

  // O servidor volta (ou o usuário abriu o endereço novo em outra aba: mesmo cookie).
  await page.unroute("**/api/events?*", refuse);
  await page.unroute("**/api/info", refuseInfo);
  try {
    await page.waitForFunction(
      () => /Conectado/.test(document.querySelector("#server-status").textContent), null, { timeout: 20000 });
  } catch { /* fica OFFLINE: o relatório mostra */ }
  out.badgeAfter = (await page.textContent("#server-status")).trim();
  out.bannerVisibleAfter = banner ? await banner.isVisible() : false;
  out.problems = problems;
  await browser.close();
  console.log(JSON.stringify(out));
})().catch((e) => { console.log(JSON.stringify({ problems: [`script: ${e.message}`] })); process.exit(0); });
