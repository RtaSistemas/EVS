// Acessibilidade (WCAG 2.2, níveis A e AA) de cada tela e janela do painel, com o axe-core.
// Uso: node a11y_check.js <url>   (precisa dos pacotes "playwright" e "axe-core" do Node)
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
    await page.waitForTimeout(400);  // fim das transições de cor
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
      if (!seen.has(f)) problems.push(`${screen}: ${f}`);  // cada falha uma vez, na 1ª tela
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
  await everyArea("escuro");
  await page.click("#btn-theme");
  await everyArea("claro");

  await page.click("#nav-system");

  await page.click("#btn-env");
  await page.waitForSelector(".tool-row", { timeout: 30000 });
  await check("ferramentas verificadas");
  await page.click("#nav-run");

  await page.click("#btn-preset-none");
  await page.check('.step-list input[value="compare_folders"]');
  await page.click("#btn-run");
  await page.waitForFunction(() => /Conclu|erro/.test(document.querySelector("#job-badge").textContent), null, { timeout: 30000 });
  await check("fim de uma simulação (claro)");
  await page.click("#btn-theme");
  await check("fim de uma simulação");

  await dialog("salvar favorito", "#btn-fav-save", "#fav-overlay");
  await page.click("#nav-system");
  await dialog("ferramentas", "#btn-tools-open", "#tools-overlay");
  await page.click("#nav-catalog");
  await dialog("importar DAT", "#btn-cat-dat", "#cmd-overlay");
  await dialog("varrer", "#btn-cat-scan", "#cmd-overlay");
  await dialog("baixar DATs", "#btn-dats-fetch", "#cmd-overlay");
  await page.click("#nav-images");
  await dialog("benchmark", "#btn-bench-open", "#cmd-overlay");

  await page.click("#btn-settings-open");
  await page.waitForSelector("#settings-nav button");
  const sections = page.locator("#settings-nav button");
  for (let i = 0; i < await sections.count(); i += 1) {
    await sections.nth(i).click();
    await check(`configurações: ${(await sections.nth(i).textContent()).trim()}`);
  }
  await page.click('.nav-item:has-text("Pastas")');
  await dialog("seletor", 'button[aria-label="Escolher arquivo para paths.dat_file"]', "#picker-overlay");

  await browser.close();
  console.log(JSON.stringify({ screens, problems }));
  process.exitCode = problems.length ? 1 : 0;  // exit() cortaria uma saída longa
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
