/* Tema escolhido, antes do primeiro desenho (sem piscar). Escuro é o padrão. */
"use strict";
const THEME_KEY = "emupipeline.theme";
try {
  if (localStorage.getItem(THEME_KEY) === "light") document.documentElement.dataset.theme = "light";
} catch { /* sem armazenamento local: fica o escuro */ }
