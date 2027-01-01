// Seletor de pasta e de arquivo nas Configurações (relatório de UX): arquivo, nova pasta, ocultos.
// Uso: node picker_check.js <url> <pasta com a.dat e .oculta>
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
  page.on("dialog", (d) => d.accept(d.type() === "prompt" ? "Nova pasta" : undefined));
  // A primeira listagem (a home, ao abrir) responde devagar: chega DEPOIS da que o
  // usuário pediu ao digitar o caminho. A tela tem que ficar na pasta pedida.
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
  await page.click('.nav-item:has-text("Pastas")');

  // Arquivo: o campo dat_file abre o seletor de arquivo e escolhe clicando no arquivo.
  await page.click('button[aria-label="Escolher arquivo para paths.dat_file"]');
  await page.waitForSelector("#picker-overlay:not(.hidden)");
  out.title = await page.textContent("#picker-title");
  out.chooseHidden = await page.locator("#btn-picker-choose").evaluate((b) => b.classList.contains("hidden"));
  await page.fill("#picker-goto", root);
  await page.press("#picker-goto", "Enter");
  await page.waitForSelector(".picker-file");
  await page.waitForTimeout(2000);  // a resposta atrasada chega aqui
  out.stayed = (await page.textContent("#picker-path")) === root && (await page.locator(".picker-file").count()) === 1;
  out.hiddenBefore = await page.locator(".picker-dir", { hasText: ".oculta" }).count();
  await page.check("#picker-hidden");
  await page.waitForSelector('.picker-dir:has-text(".oculta")');
  out.hiddenAfter = await page.locator(".picker-dir", { hasText: ".oculta" }).count();
  await page.uncheck("#picker-hidden");
  await page.click('.picker-file:has-text("a.dat")');
  out.datValue = await page.inputValue("#cfg-paths-dat_file");

  // Pasta: o campo images abre o seletor de pasta, cria uma pasta nova e escolhe.
  // A lista da abertura chega entre o digitar e o Enter: o que foi digitado tem que ficar.
  slow = 700;
  await page.click('button[aria-label="Escolher pasta para paths.images"]');
  await page.waitForSelector("#picker-overlay:not(.hidden)");
  out.folderTitle = await page.textContent("#picker-title");
  out.mkdirVisible = await page.isVisible("#btn-picker-mkdir");
  out.shortcuts = await page.locator("#picker-shortcuts button").count();
  const listed = page.waitForResponse((r) => r.url().includes("/api/fs/dirs"));
  await page.fill("#picker-goto", root);
  await listed;
  await page.waitForSelector("#btn-picker-choose:not([disabled])");
  out.typedKept = (await page.inputValue("#picker-goto")) === root;
  // Lista lenta e clique logo em seguida: a pasta nova tem que nascer na pasta pedida.
  slow = 700;
  await page.fill("#picker-goto", root);
  await page.press("#picker-goto", "Enter");
  await page.click("#btn-picker-mkdir");
  slow = 0;
  await page.waitForFunction((r) => document.querySelector("#picker-path").textContent === `${r}/Nova pasta`, root);
  await page.click("#btn-picker-choose");
  out.imagesValue = await page.inputValue("#cfg-paths-images");
  await browser.close();
  console.log(JSON.stringify({ ...out, problems }));
  process.exit(problems.length ? 1 : 0);
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
