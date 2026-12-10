/* SIJARA Collapsible Accordion Sidebar, Desktop Icon Rail & Mobile Drawer (Zero external dependencies, strict CSP compliant) */
(function () {
  "use strict";

  const sidebar = document.getElementById("sijaraSidebar");
  if (!sidebar) return;

  const STORAGE_KEY = "sijara.sidebar.collapsed";
  const groups = Array.from(sidebar.querySelectorAll("[data-nav-group]"));
  const collapseBtn = document.getElementById("sijaraSidebarCollapse");

  function setDesktopCollapsed(collapsed) {
    document.body.classList.toggle("sijara-sidebar-collapsed", collapsed);
    if (collapseBtn) {
      collapseBtn.setAttribute("aria-pressed", collapsed ? "true" : "false");
      collapseBtn.setAttribute("title", collapsed ? "Perlebar navigasi" : "Lipat navigasi");
    }
    try {
      window.localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0");
    } catch (_err) {
      /* ignore storage errors in private mode */
    }
  }

  if (collapseBtn) {
    try {
      if (window.innerWidth >= 768 && window.localStorage.getItem(STORAGE_KEY) === "1") {
        setDesktopCollapsed(true);
      }
    } catch (_err) {
      /* ignore */
    }

    collapseBtn.addEventListener("click", function () {
      setDesktopCollapsed(!document.body.classList.contains("sijara-sidebar-collapsed"));
    });
  }

  function setGroupOpen(groupEl, open) {
    const btn = groupEl.querySelector(".sijara-nav-group-btn");
    groupEl.classList.toggle("is-open", open);
    if (btn) {
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    }
  }

  // Single-open accordion behavior (auto-expands rail if clicked while collapsed on desktop)
  groups.forEach(function (groupEl) {
    const btn = groupEl.querySelector(".sijara-nav-group-btn");
    if (!btn) return;
    btn.addEventListener("click", function () {
      if (document.body.classList.contains("sijara-sidebar-collapsed")) {
        setDesktopCollapsed(false);
        groups.forEach(function (other) {
          setGroupOpen(other, other === groupEl);
        });
        return;
      }
      const willOpen = !groupEl.classList.contains("is-open");
      groups.forEach(function (other) {
        if (other !== groupEl) {
          setGroupOpen(other, false);
        }
      });
      setGroupOpen(groupEl, willOpen);
    });
  });

  // Mobile drawer controls (< 768px)
  const openBtn = document.getElementById("sijaraDrawerOpen");
  const closeBtn = document.getElementById("sijaraDrawerClose");
  const backdrop = document.getElementById("sijaraSidebarBackdrop");

  function setDrawerOpen(open) {
    sidebar.classList.toggle("is-drawer-open", open);
    if (backdrop) {
      backdrop.classList.toggle("is-visible", open);
    }
    document.body.classList.toggle("sijara-drawer-locked", open);
    if (openBtn) {
      openBtn.setAttribute("aria-expanded", open ? "true" : "false");
      if (!open) openBtn.focus();
    }
  }

  if (openBtn) {
    openBtn.addEventListener("click", function () {
      setDrawerOpen(!sidebar.classList.contains("is-drawer-open"));
    });
  }
  if (closeBtn) {
    closeBtn.addEventListener("click", function () {
      setDrawerOpen(false);
    });
  }
  if (backdrop) {
    backdrop.addEventListener("click", function () {
      setDrawerOpen(false);
    });
  }

  // Close mobile drawer when selecting a navigation link or pressing Escape
  sidebar.querySelectorAll("a.nav-link").forEach(function (link) {
    link.addEventListener("click", function () {
      if (window.innerWidth < 768 && sidebar.classList.contains("is-drawer-open")) {
        setDrawerOpen(false);
      }
    });
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && sidebar.classList.contains("is-drawer-open")) {
      setDrawerOpen(false);
    }
  });
})();
