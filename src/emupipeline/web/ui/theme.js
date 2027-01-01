/* The selected theme, before the first drawing (no flash). Dark is the default. */
"use strict";
const THEME_KEY = "emupipeline.theme";
try {
  if (localStorage.getItem(THEME_KEY) === "light") document.documentElement.dataset.theme = "light";
} catch { /* no local storage: the theme stays dark */ }
