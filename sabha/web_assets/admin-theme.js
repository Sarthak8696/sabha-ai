(() => {
  const storageKey = "sabhaAdminAppearance";
  const sidebarKey = "sabhaAdminSidebar";
  const preference = window.matchMedia("(prefers-color-scheme: dark)");
  let selected = "system";
  let expanded = false;
  try {
    const saved = localStorage.getItem(storageKey);
    if (saved === "light" || saved === "dark") selected = saved;
    expanded = localStorage.getItem(sidebarKey) === "expanded";
  } catch {
    // A restricted browser can still apply the theme for the current page.
  }

  function apply() {
    document.documentElement.dataset.theme = selected === "system"
      ? preference.matches ? "dark" : "light"
      : selected;
  }

  apply();
  document.documentElement.dataset.sidebar = expanded ? "expanded" : "collapsed";
  preference.addEventListener("change", apply);
  document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("rail-toggle");
    function updateSidebar() {
      const action = expanded ? "Collapse sidebar" : "Expand sidebar";
      document.documentElement.dataset.sidebar = expanded ? "expanded" : "collapsed";
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.setAttribute("aria-label", action);
      toggle.querySelector(".rail-tip").textContent = action;
    }
    updateSidebar();
    toggle.addEventListener("click", () => {
      expanded = !expanded;
      updateSidebar();
      try {
        localStorage.setItem(sidebarKey, document.documentElement.dataset.sidebar);
      } catch {
        // The sidebar still works when storage is unavailable.
      }
    });
    for (const control of document.querySelectorAll('input[name="appearance"]')) {
      control.checked = control.value === selected;
      control.addEventListener("change", () => {
        selected = control.value;
        apply();
        try {
          localStorage.setItem(storageKey, selected);
        } catch {
          // The in-page choice remains active when storage is unavailable.
        }
      });
    }
  });
})();
