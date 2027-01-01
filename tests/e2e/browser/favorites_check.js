// Sequência e favoritos: ordem pelos botões e pelo mouse, salvar, recarregar, substituir, apagar.
// Uso: node favorites_check.js <url>
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
  const problems = [];
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  // 400 e 409: as recusas que este roteiro provoca (sem nome, nome repetido).
  page.on("console", (m) => { if (m.type() === "error" && !/40[049]/.test(m.text())) problems.push(m.text()); });
  const order = () => page.locator("#seq-list .seq-item").evaluateAll((all) => all.map((n) => n.dataset.id).join(" "));
  const expect = async (what, got, want) => { if (got !== want) problems.push(`${what}: "${got}" e não "${want}"`); };
  const pick = (id) => page.locator(`#step-list input[value="${id}"]`).check();
  const warnings = () => page.locator("#seq-warnings li").count();
  const save = async (name) => {
    await page.click("#btn-fav-save");
    await page.fill("#fav-name", name);
    await page.keyboard.press("Enter");
  };

  await page.goto(url);
  await page.waitForSelector('.step-list input[value="compare_folders"]');
  await page.click("#btn-preset-none");
  // Marcados fora de ordem: entram na recomendada, sem aviso.
  for (const id of ["convert_webp", "organize_images", "upscale_images"]) await pick(id);
  await expect("recomendada", await order(), "organize_images upscale_images convert_webp");
  if (await warnings()) problems.push("aviso na ordem recomendada");
  if (await page.locator("#btn-seq-reset").isVisible()) problems.push("botão de ordem recomendada à toa");

  // Teclado: desce o primeiro duas vezes; o foco acompanha o step.
  await page.focus('[data-id="organize_images"] .seq-down');
  await page.keyboard.press("Enter");
  await expect("desceu", await order(), "upscale_images organize_images convert_webp");
  await page.keyboard.press("Enter");
  await expect("desceu de novo", await order(), "upscale_images convert_webp organize_images");
  await expect("foco", await page.evaluate(() => document.activeElement.getAttribute("aria-label")), "Subir Organizar imagens pelo DAT");
  if (await warnings() !== 2) problems.push(`avisos de ordem: ${await warnings()}`);
  // Mouse: arrasta o segundo para cima do primeiro.
  await page.dragAndDrop('[data-id="convert_webp"]', '[data-id="upscale_images"]', { targetPosition: { x: 60, y: 3 } });
  await expect("arrastou", await order(), "convert_webp upscale_images organize_images");
  // Com a ordem à mão, o step novo entra no fim.
  await pick("dat_split");
  await expect("novo no fim", await order(), "convert_webp upscale_images organize_images dat_split");
  await page.click('[data-id="dat_split"] .seq-remove');
  if (await page.locator('#step-list input[value="dat_split"]').isChecked()) problems.push("tirar não desmarcou");

  // Salvar, com as opções.
  await page.locator('input[name="mode"][value="audit"]').check({ force: true });
  await page.fill("#opt-threads", "2");
  await page.selectOption("#opt-errors", "continue");
  await save("Noite");
  await page.waitForFunction(() => document.querySelector("#fav-select").value === "Noite");
  await save("Outro");
  await page.waitForFunction(() => document.querySelector("#fav-select").value === "Outro");
  // Mudar a tela diz que o favorito não é mais o que está nela.
  await page.click("#btn-seq-reset");
  await page.locator('input[name="mode"][value="dry-run"]').check({ force: true });
  if (!/Alterado/.test(await page.textContent("#fav-status"))) problems.push("mudança não dita");
  // Outro carrega de volta tudo que foi salvo, também depois de recarregar a página.
  await page.reload();
  await page.waitForSelector("#seq-list .seq-item");
  await page.selectOption("#fav-select", "Noite");
  await expect("carregado", await order(), "convert_webp upscale_images organize_images");
  const options = () => page.evaluate(() => [document.querySelector("input[name=mode]:checked").value,
    document.querySelector("#opt-threads").value, document.querySelector("#opt-errors").value].join(" "));
  await expect("opções", await options(), "audit 2 continue");
  if (await page.textContent("#fav-status")) problems.push("favorito recém-carregado dito como alterado");

  // Nome que já existe (com outras maiúsculas): pergunta antes de trocar; Esc não grava nada.
  await page.click("#btn-fav-save");
  await page.fill("#fav-name", "outro");
  await page.click("#btn-fav-ok");
  await page.waitForFunction(() => document.querySelector("#btn-fav-ok").textContent === "Substituir");
  await page.keyboard.press("Escape");
  await expect("foco ao voltar", await page.evaluate(() => document.activeElement.id), "btn-fav-save");
  // Sem nome: recusado, com o motivo.
  await save("   ");
  await page.waitForFunction(() => /nome/.test(document.querySelector("#fav-error").textContent));
  await page.keyboard.press("Escape");

  await page.selectOption("#fav-select", "Outro");
  await page.click("#btn-fav-delete");
  await page.click("#btn-favdel-ok");
  await page.waitForFunction(() => document.querySelectorAll("#fav-select option").length === 2);

  // Roda na ordem escolhida.
  await page.selectOption("#fav-select", "Noite");
  await page.click("#btn-run");
  await page.waitForFunction(() => document.querySelectorAll("#missing-overlay:not(.hidden), #timeline li").length > 0);
  const go = page.locator("#missing-overlay:not(.hidden) #btn-missing-run");  // sem upscayl
  if (await go.count()) await go.click();
  await page.waitForFunction(() => /Conclu|erro/.test(document.querySelector("#job-badge").textContent), null, { timeout: 30000 });
  const ran = await page.evaluate(async () => (await (await fetch("/api/status")).json()).job.steps.map((s) => s.id).join(" "));
  await expect("rodou", ran, "convert_webp upscale_images organize_images");

  await browser.close();
  console.log(JSON.stringify({ problems }));
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e).slice(0, 800)] })); process.exit(1); });
