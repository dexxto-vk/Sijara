/* SIJARA Collapsible Accordion Sidebar & Mobile Drawer (Zero external dependencies, strict CSP compliant) */
(function () {
  "use strict";

  const sidebar = document.getElementById("sijaraSidebar");
  if (!sidebar) return;

  const groups = Array.from(sidebar.querySelectorAll("[data-nav-group]"));

  function setGroupOpen(groupEl, open) {
    const btn = groupEl.querySelector(".sijara-nav-group-btn");
    groupEl.classList.toggle("is-open", open);
    if (btn) {
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    }
  }

  // Single-open accordion behavior
  groups.forEach(function (groupEl) {
    const btn = groupEl.querySelector(".sijara-nav-group-btn");
    if (!btn) return;
    btn.addEventListener("click", function () {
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
