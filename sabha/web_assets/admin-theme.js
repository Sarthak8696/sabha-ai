(() => {
  const storageKey = "sabhaAdminAppearance";
  const sidebarKey = "sabhaAdminSidebar";
  const preference = window.matchMedia("(prefers-color-scheme: dark)");
  let selected = "light";
  let expanded = false;
  try {
    const saved = localStorage.getItem(storageKey);
    if (saved === "light" || saved === "dark" || saved === "system") selected = saved;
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
    const dock = document.getElementById("workspace-sidebar");
    const desktop = window.matchMedia("(width > 900px)");
    function setSidebar(next) {
      expanded = next;
      const action = expanded ? "Collapse sidebar" : "Expand sidebar";
      document.documentElement.dataset.sidebar = expanded ? "expanded" : "collapsed";
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.setAttribute("aria-label", action);
      toggle.querySelector(".rail-tip").textContent = action;
      try {
        localStorage.setItem(sidebarKey, document.documentElement.dataset.sidebar);
      } catch {
        // The sidebar still works when storage is unavailable.
      }
    }
    setSidebar(expanded);
    toggle.addEventListener("click", () => setSidebar(!expanded));
    document.addEventListener("pointerdown", event => {
      if (expanded && desktop.matches && !dock.contains(event.target)) setSidebar(false);
    });
    dock.addEventListener("click", event => {
      if (expanded && desktop.matches && event.target.closest(".navigation a")) setSidebar(false);
    });
    dock.addEventListener("keydown", event => {
      if (event.key !== "Escape" || !expanded || !desktop.matches) return;
      setSidebar(false);
      toggle.focus();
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
