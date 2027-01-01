// Tela de Configurações (EVS-WO-006) num navegador de verdade.
// Uso: node settings_check.js <url> <edit|empty>   (precisa do pacote "playwright" do Node)
//   edit:  recusa campo inválido, grava, mostra o histórico e o que mudou, usa o seletor de pasta
//   empty: sem configuração, o painel abre sozinho nas Configurações
const { chromium } = require("playwright");

(async () => {
  const [url, mode] = process.argv.slice(2);
  const problems = [];
  const out = {};
  const browser = await chromium.launch();
  const page = await browser.newPage();
  page.on("console", (m) => {
    // 422 é a recusa esperada (campo inválido); o resto é problema.
    if (m.type() === "error" && !/status of 422/.test(m.text())) problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) =>
      console.error(`CSP: ${e.violatedDirective} ${e.blockedURI}`));
  });
  page.on("dialog", (d) => d.accept());
  await page.goto(url);

  if (mode === "empty") {
    await page.waitForSelector("#settings-overlay:not(.hidden) #cfg-paths-images", { timeout: 15000 });
    out.opened = true;
    out.alert = await page.textContent("#config-alert");
    // Falta configurar não é erro: âmbar. Todo estado tem desenho além da cor e do texto.
    out.alertColor = await page.evaluate(() => getComputedStyle(document.querySelector("#config-alert")).color);
    out.warnColor = await page.evaluate(() => {
      const probe = document.body.appendChild(document.createElement("i"));
      probe.style.color = "var(--warn)";
      const color = getComputedStyle(probe).color;
      probe.remove();
      return color;
    });
    await page.waitForFunction(() => /Conectado/.test(document.querySelector("#server-status").textContent));
    out.noIcon = await page.evaluate(() =>
      [...document.querySelectorAll(".badge, .tag-missing, .nav-note-warn:not(:empty), #config-alert")]
        .filter((e) => getComputedStyle(e, "::before").maskImage.indexOf("icons/") < 0)
        .map((e) => e.id || e.textContent));
    out.tagsSeen = await page.locator(".tag-missing").count();
    const waiting = () => [...document.querySelectorAll("main .hint, main .muted, .view .hint, .view .muted, .badge, #pv-image option")]
      .filter((e) => /Carregando|Verificando|Ferramentas…|Clique em/.test(e.textContent)).map((e) => e.id || e.textContent);
    for (let i = 0; i < 20; i += 1) {
      out.waiting = await page.evaluate(waiting);
      if (!out.waiting.length) break;
      await page.waitForTimeout(250);
    }
    out.cards = {};
    for (const id of ["tri-summary", "cat-summary", "dats-summary", "orig-summary", "env-badge"]) {
      out.cards[id] = await page.textContent(`#${id}`);
    }
  } else {
    await page.waitForSelector('.step-list input[value="compare_folders"]');
    await page.click("#btn-settings-open");
    await page.waitForFunction(() => /^Versão \d+ /.test(document.querySelector("#settings-where").textContent));
    const before = Number((await page.textContent("#settings-where")).match(/^Versão (\d+)/)[1]);
    await page.click('.nav-item:has-text("Vídeos")');
    await page.fill("#cfg-videos-crf", "99");
    await page.press("#cfg-videos-crf", "Tab");
    await page.click("#btn-settings-save");
    await page.waitForSelector(".cfg-error");
    out.refused = await page.textContent(".cfg-error");
    await page.fill("#cfg-videos-crf", "22");
    await page.press("#cfg-videos-crf", "Tab");
    await page.click("#btn-settings-save");
    await page.waitForFunction((v) => document.querySelector("#settings-where").textContent.startsWith(`Versão ${v + 1} `), before);
    out.where = await page.textContent("#settings-where");
    out.before = before;

    await page.click('.nav-item:has-text("Histórico")');
    await page.waitForSelector(".cfg-rev");
    out.revisions = await page.locator(".cfg-rev").count();
    await page.locator(".cfg-rev").nth(1).locator('button:has-text("o que muda")').click();
    await page.waitForSelector(".cfg-diff");
    out.diff = await page.textContent(".cfg-diff");

    await page.click('.nav-item:has-text("Pastas")');
    await page.click('button[aria-label="Escolher pasta para paths.images"]');
    await page.waitForSelector("#picker-overlay:not(.hidden) .picker-dir");
    await page.locator(".picker-dir:has(.ico-folder)").first().click();
    await page.waitForTimeout(300);
    const chosen = await page.textContent("#picker-path");
    await page.click("#btn-picker-choose");
    out.picked = (await page.inputValue("#cfg-paths-images")) === chosen;
    out.dirty = await page.isVisible("#settings-dirty");
  }
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
