"use strict";

// Light/dark mode switch shared by every page. /theme-boot.js sets data-theme before first
// paint (the saved choice, or else the system preference); styles.css keys dark mode on it.
(() => {
  const root = document.documentElement;
  const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
  // Whether the person picked a theme with the switch; until they do, follow the system.
  let chosen = false;
  try {
    chosen = ["light", "dark"].includes(localStorage.getItem("theme"));
  } catch (e) {
    // Storage blocked: follow the system until the switch is used.
  }

  function currentTheme() {
    return root.dataset.theme || (darkQuery.matches ? "dark" : "light");
  }

  function render() {
    const button = document.getElementById("theme-toggle");
    if (!button) return;
    const dark = currentTheme() === "dark";
    // The label names the action ("Light mode" while dark is on), so don't also expose
    // aria-pressed: "Light mode, pressed" would announce the wrong theme as active.
    button.classList.toggle("is-dark", dark);
    button.querySelector(".theme-label").textContent = dark ? "Light mode" : "Dark mode";
    button.title = dark ? "Switch to light mode" : "Switch to dark mode";
    const bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.content = dark ? "#121a16" : "#2e6a4c";
  }

  function toggle() {
    const next = currentTheme() === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    chosen = true;
    try {
      localStorage.setItem("theme", next);
    } catch (e) {
      // Storage can be unavailable (private mode); the switch still works for this visit.
    }
    render();
  }

  document.getElementById("theme-toggle")?.addEventListener("click", toggle);
  darkQuery.addEventListener("change", () => {
    if (!chosen) root.dataset.theme = darkQuery.matches ? "dark" : "light";
    render();
  });
  // The switch used in another tab: apply its choice here too, so a later system change
  // doesn't override it in this tab.
  window.addEventListener("storage", (event) => {
    if (event.key !== "theme" && event.key !== null) return; // null: storage was cleared
    const saved = event.key === null ? null : event.newValue;
    chosen = saved === "light" || saved === "dark";
    root.dataset.theme = chosen ? saved : darkQuery.matches ? "dark" : "light";
    render();
  });
  render();
})();
