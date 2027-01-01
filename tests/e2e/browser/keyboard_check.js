// O que o axe-core não vê: percorre o painel inteiro só com Tab (nome legível, foco visível e
// não coberto), confere a leitura por leitor de tela e o zoom de 200% e 400%.
// Uso: node keyboard_check.js <url>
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

  // 1. Tab por tudo, em cada área.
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
      // O foco pode estar desenhado no irmão visível (rádio escondido do seletor de modo).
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
    if (!/\p{L}{2,}/u.test(at.name)) problems.push(`sem nome legível: ${at.id} ("${at.name}")`);
    if (!at.ring) problems.push(`foco invisível: ${at.id}`);
    if (at.covered) problems.push(`foco coberto: ${at.id}`);
  }
  }

  // 2. Leitor de tela: títulos para navegar, log calado, andamento e fim anunciados.
  const headings = await page.locator("h2").count();
  if (headings < 10) problems.push(`só ${headings} títulos h2`);
  if (await page.locator("#log-output[aria-live=polite]").count()) problems.push("o log anuncia cada linha");
  await page.click("#btn-preset-none");
  await page.check('.step-list input[value="compare_folders"]');
  await page.click("#btn-run");
  await page.waitForFunction(() => /Conclu|erro/.test(document.querySelector("#job-badge").textContent));
  const bar = page.getByRole("progressbar");
  if (await bar.count() !== 1) problems.push("sem progressbar");
  else if (await bar.getAttribute("aria-valuenow") !== "100") problems.push("progressbar não chegou a 100");
  await page.waitForFunction(() => /conclu|erro/i.test(document.querySelector("#announce").textContent + document.querySelector("#announce-error").textContent), null, { timeout: 3000 })
    .catch(() => problems.push("o fim não foi anunciado"));
  if (await page.locator('.tl-icon[role="img"][aria-label]').count() !== 1) problems.push("estado do step sem nome");

  // 3. Um erro não some sozinho.
  await page.evaluate(() => toast("Falhou de propósito", true));
  await page.waitForTimeout(7000);
  if (!await page.isVisible("#toast")) problems.push("a mensagem de erro sumiu sozinha");
  else {
    await page.click("#toast button");
    if (await page.isVisible("#toast")) problems.push("a mensagem de erro não fecha");
  }

  // 4. Zoom de 200% e 400% numa tela de 1366: nada sai pela direita.
  for (const width of [683, 342]) {
    await page.setViewportSize({ width, height: width === 683 ? 384 : 192 });
    for (const [area, open] of [["run", null], ["images", null], ["results", null], ["run", "#btn-settings-open"],
      ["system", "#btn-tools-open"], ["catalog", "#btn-cat-scan"]]) {
      await page.click(`#nav-${area}`);
      if (open) await page.click(open);
      await page.waitForTimeout(300);
      // Um caminho longo sem ponto de quebra (o da máquina varia).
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
        if (!reachable) problems.push(`${width}px ${open}: o último botão não aparece`);
        await page.keyboard.press("Escape");
      }
    }
  }
  await browser.close();
  console.log(JSON.stringify({ stops, problems }));
  process.exitCode = problems.length ? 1 : 0;
})().catch((e) => { console.log(JSON.stringify({ problems: [String(e)] })); process.exit(1); });
