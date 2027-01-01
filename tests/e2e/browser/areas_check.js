// As áreas do painel: trocar, voltar, tema claro, letra legível, um botão principal por área.
// Uso: node areas_check.js <url>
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
    if (views.join() !== `view-${a}`) bad.push(`à vista: ${views}`);
    const here = [...document.querySelectorAll('#nav a[aria-current="page"]')].map((n) => n.id).join();
    if (here !== `nav-${a}`) bad.push(`marcado no menu: ${here}`);
    const main = [...document.querySelectorAll(".view .btn-primary")].filter((b) => b.offsetParent);
    if (main.length > 1) bad.push(`${main.length} botões principais`);
    for (const e of document.querySelectorAll("#app *")) {
      if (!e.offsetParent || ![...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) continue;
      const s = getComputedStyle(e);
      if (parseFloat(s.fontSize) < 13) bad.push(`letra de ${s.fontSize}: ${e.id || e.className || e.tagName}`);
      if (s.textTransform === "uppercase") bad.push(`maiúsculas: ${e.id || e.className || e.tagName}`);
    }
    if (document.documentElement.scrollWidth > innerWidth) bad.push(`passa da tela: ${document.documentElement.scrollWidth}`);
    return [...new Set(bad)];
  }, area);

  for (const width of [1920, 1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    for (const area of AREAS) {
      await page.click(`#nav-${area}`);
      for (const b of await look(area)) problems.push(`${width}px ${area}: ${b}`);
    }
  }
  // Voltar do navegador e endereço direto.
  await page.goBack();
  await page.waitForTimeout(200);
  for (const b of await look("results")) problems.push(`voltar: ${b}`);
  await page.reload();
  for (const b of await look("results")) problems.push(`recarregar: ${b}`);

  // O botão de rodar fica à vista sem rolar, em janelas de PC.
  await page.click("#nav-run");
  for (const [width, height] of [[1366, 768], [1024, 700], [1920, 1080]]) {
    await page.setViewportSize({ width, height });
    const r = await page.locator("#btn-run").boundingBox();
    if (r.y + r.height > height) problems.push(`${width}x${height}: botão de rodar fora da tela`);
  }

  // Um erro fica na tela até ser fechado: não pode cobrir o menu.
  for (const width of [1366, 1024, 700]) {
    await page.setViewportSize({ width, height: 768 });
    await page.evaluate(() => toast("Falhou de propósito, com um texto comprido que ocupa a largura toda", true));
    // A altura do cabeçalho é medida no quadro seguinte ao da mudança de tamanho.
    await page.evaluate(() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok))));
    const over = await page.evaluate(() => {
      const t = document.querySelector("#toast").getBoundingClientRect();
      return [...document.querySelectorAll("#header a, #header button")].filter((n) => {
        const r = n.getBoundingClientRect();
        return r.left < t.right && r.right > t.left && r.top < t.bottom && r.bottom > t.top;
      }).map((n) => n.id);
    });
    if (over.length) problems.push(`${width}px: a mensagem cobre ${over}`);
    await page.click("#btn-toast-close");
  }

  // Rodando: dá para ver em qualquer área.
  await page.evaluate(() => { state.running = true; state.job = { id: "x", status: "running", mode: "dry-run", steps: [
    { id: "a", label: "A", menu_number: 1, state: "done", stats: {} }, { id: "b", label: "B", menu_number: 2, state: "running", stats: {} }] }; renderJob(); });
  await page.click("#nav-images");
  if (!/50\s?%/.test(await page.textContent("#nav-run"))) problems.push("andamento não aparece no menu");

  // Tema claro: muda, e continua depois de recarregar.
  const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const dark = await background();
  await page.click("#btn-theme");
  const light = await background();
  if (light === dark) problems.push("o tema não mudou");
  await page.reload();
  if (await background() !== light) problems.push("o tema não foi lembrado");

  await browser.close();
  console.log(JSON.stringify({ problems }));
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e).slice(0, 500)] })); process.exit(1); });
