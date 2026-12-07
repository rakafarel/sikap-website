/* ===== Menu sidebar geser untuk layar kecil (fallback lama) ===== */
(function () {
  var body = document.body;
  var toggle = document.getElementById("menuToggle");
  var backdrop = document.getElementById("sidebarBackdrop");
  if (!toggle || !backdrop) return;

  function setOpen(open) {
    body.classList.toggle("sidebar-open", open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  toggle.addEventListener("click", function () { setOpen(true); });
  backdrop.addEventListener("click", function () { setOpen(false); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") setOpen(false); });

  document.querySelectorAll(".sidebar a").forEach(function (a) {
    a.addEventListener("click", function () { setOpen(false); });
  });

  window.matchMedia("(min-width: 992px)").addEventListener("change", function (e) {
    if (e.matches) setOpen(false);
  });
})();

/* ===== Helper penyimpanan aman (anti error pada profil tertentu) ===== */
function safeGetStorage(storage, key) {
  try {
    return storage ? storage.getItem(key) : null;
  } catch (e) {
    return null;
  }
}

function safeSetStorage(storage, key, value) {
  try {
    if (storage) storage.setItem(key, value);
  } catch (e) {}
}

/* ===== Deteksi Role Aktif Berdasarkan Sidebar / URL ===== */
function detectCurrentRole() {
  const sidebar = document.getElementById("sidebar");
  const path = window.location.pathname;
  if ((sidebar && sidebar.classList.contains("sidebar-dosen")) || path.startsWith("/dosen") || path.startsWith("/dashboard/dosen")) {
    return "dosen";
  }
  if ((sidebar && sidebar.classList.contains("sidebar-admin")) || path.startsWith("/admin") || path.startsWith("/dashboard/admin")) {
    return "admin";
  }
  return "mahasiswa";
}

/* ===== Toast / pop up notifikasi ===== */
(function () {
  window.showToast = function (message, type = "info") {
    let container = document.querySelector(".toast-stack");
    if (!container) {
      container = document.createElement("div");
      container.className = "toast-stack";
      document.body.appendChild(container);
    }

    const icons = {
      success: "bi-check-circle-fill",
      danger: "bi-x-circle-fill",
      warning: "bi-exclamation-triangle-fill",
      info: "bi-info-circle-fill"
    };

    const toast = document.createElement("div");
    toast.className = `toast-item toast-${type}`;

    const iconEl = document.createElement("i");
    iconEl.className = `bi ${icons[type] || icons.info}`;

    const textEl = document.createElement("div");
    textEl.className = "toast-text";
    textEl.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.innerHTML = "&times;";
    closeBtn.addEventListener("click", () => toast.remove());

    toast.append(iconEl, textEl, closeBtn);
    container.appendChild(toast);

    setTimeout(() => {
      toast.classList.add("out");
      setTimeout(() => toast.remove(), 300);
    }, 2400);
  };

  document.querySelectorAll("#flash-data span").forEach(function (s) {
    window.showToast(s.textContent.trim(), s.dataset.category);
  });

  /* Cek kelulusan KP hanya pada halaman/sidebar Mahasiswa */
  var taLinks = document.querySelectorAll(
    '.sidebar:not(.sidebar-dosen):not(.sidebar-admin) a[href^="/mahasiswa/ta/"], #mobileBottomNav [data-tab="ta"][data-sheet="sheetTA"], #sheetTA a[href^="/mahasiswa/ta/"]'
  );
  if (taLinks.length) {
    var kpLulus = null;
    fetch("/api/status-kp", { cache: "no-store", credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) kpLulus = d.lulus; })
      .catch(function () {});

    taLinks.forEach(function (el) {
      el.addEventListener("click", function (e) {
        if (kpLulus !== false) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        window.showToast("Modul Tugas Akhir baru bisa diakses setelah Anda lulus Sidang Kerja Praktek (KP).", "danger");
      }, true);
    });
  }
})();

/* ===== Animasi SVG Track & Matrix Hero Banner ===== */
document.addEventListener("DOMContentLoaded", () => {
  const track = document.getElementById("spTrackFill");
  if (track) {
    const progressRatio = 0.75;
    const totalLen = track.getTotalLength();
    track.style.strokeDasharray = totalLen;
    track.style.strokeDashoffset = totalLen;

    requestAnimationFrame(() => {
      track.style.strokeDashoffset = totalLen * (1 - progressRatio);
    });
  }

  const canvas = document.getElementById("matrixCanvas");
  if (canvas && canvas.parentElement) {
    const ctx = canvas.getContext("2d");
    const characters = "011001010{}<>/=+$#@;*INF";
    const fontSize = 13;
    let columns = 0;
    let drops = [];

    function resizeCanvas() {
      canvas.width = canvas.parentElement.offsetWidth;
      canvas.height = canvas.parentElement.offsetHeight;
      columns = Math.max(1, Math.floor(canvas.width / fontSize));
      drops = Array(columns).fill(1);
    }
    resizeCanvas();
    window.addEventListener("resize", resizeCanvas);

    function drawMatrix() {
      ctx.fillStyle = "rgba(15, 27, 61, 0.2)";
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      ctx.fillStyle = "#0284C7";
      ctx.font = `${fontSize}px monospace`;

      for (let i = 0; i < drops.length; i++) {
        const text = characters.charAt(Math.floor(Math.random() * characters.length));
        ctx.fillText(text, i * fontSize, drops[i] * fontSize);

        if (drops[i] * fontSize > canvas.height && Math.random() > 0.975) {
          drops[i] = 0;
        }
        drops[i]++;
      }
    }
    setInterval(drawMatrix, 45);
  }
});

/* ===== Sidebar Collapse, Theme Toggle, Quick Search & Mobile Bottom Nav ===== */
document.addEventListener("DOMContentLoaded", () => {
  const htmlEl = document.documentElement;
  const sidebar = document.getElementById("sidebar");
  const sidebarMenu = sidebar ? sidebar.querySelector(".sidebar-menu") : null;
  const collapseBtn = document.getElementById("sidebarCollapseBtn");
  const logoToggle = document.getElementById("sidebarLogoToggle");
  const currentRole = detectCurrentRole();
  const collapseStateKey = `sikap_open_collapses_${currentRole}`;
  let isNavigating = false;

  function persistSidebarCollapsed(isCollapsed) {
    const val = isCollapsed ? "true" : "false";
    safeSetStorage(window.localStorage, "mhsSidebarCollapsed", val);
    safeSetStorage(window.localStorage, "dosenSidebarCollapsed", val);
    safeSetStorage(window.localStorage, "adminSidebarCollapsed", val);
  }

  function toggleSidebarCollapse(e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    if (!sidebar) return;
    const nextCollapsed = !htmlEl.classList.contains("sidebar-is-collapsed");
    htmlEl.classList.toggle("sidebar-is-collapsed", nextCollapsed);
    persistSidebarCollapsed(nextCollapsed);
  }

  if (collapseBtn && sidebar) {
    collapseBtn.addEventListener("click", toggleSidebarCollapse);
  }

  if (logoToggle && sidebar) {
    logoToggle.addEventListener("click", toggleSidebarCollapse);
    logoToggle.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        toggleSidebarCollapse(e);
      }
    });
  }

  function saveCollapseStates() {
    if (!sidebarMenu || window.innerWidth < 768) return;
    const openIds = Array.from(sidebarMenu.querySelectorAll(".collapse.show"))
      .map((el) => el.id)
      .filter(Boolean);
    safeSetStorage(window.sessionStorage, collapseStateKey, JSON.stringify(openIds));
  }

  function restoreCollapseStates() {
    if (!sidebar || window.innerWidth < 768) return;
    let savedOpenIds = [];
    try {
      savedOpenIds = JSON.parse(safeGetStorage(window.sessionStorage, collapseStateKey) || "[]");
    } catch (e) {
      savedOpenIds = [];
    }
    savedOpenIds.forEach((id) => {
      const colEl = document.getElementById(id);
      const togEl = sidebar.querySelector(`[data-bs-target="#${id}"], a[href="#${id}"]`);
      if (colEl) colEl.classList.add("show");
      if (togEl) togEl.setAttribute("aria-expanded", "true");
    });
  }

  function setActiveDesktopLink() {
    if (!sidebar) return;
    const path = window.location.pathname;
    const allLinks = sidebar.querySelectorAll(".nav-link-custom");
    if (!allLinks.length) return;

    restoreCollapseStates();

    const candidateLinks = Array.from(sidebar.querySelectorAll("a[href]")).filter((a) => {
      const href = a.getAttribute("href");
      return href && href !== "/" && !href.startsWith("#");
    });

    // Prioritaskan kecocokan persis, lalu prefix terpanjang (mis. /dosen/ta/12/terima -> /dosen/ta)
    let matchedLink = candidateLinks.find((a) => path === a.getAttribute("href"));
    if (!matchedLink) {
      matchedLink = candidateLinks
        .filter((a) => path.startsWith(a.getAttribute("href") + "/"))
        .sort((a, b) => b.getAttribute("href").length - a.getAttribute("href").length)[0];
    }

    if (matchedLink && matchedLink.classList.contains("nav-link-custom")) {
      allLinks.forEach((el) => el.classList.remove("active"));
      matchedLink.classList.add("active");

      // Jika link berada di dalam submenu collapse, aktifkan & buka juga induknya
      const parentCollapse = matchedLink.closest(".collapse");
      if (parentCollapse && parentCollapse.id) {
        parentCollapse.classList.add("show");
        const parentToggle = sidebar.querySelector(
          `[data-bs-target="#${parentCollapse.id}"], a[href="#${parentCollapse.id}"]`
        );
        if (parentToggle) {
          parentToggle.classList.add("active");
          parentToggle.setAttribute("aria-expanded", "true");
        }
      }
    }
  }

  if (sidebar) {
    const allSidebarLinks = sidebar.querySelectorAll(".nav-link-custom");
    const navLinksToDelay = sidebar.querySelectorAll(
      'a[href^="/mahasiswa"]:not([data-bs-toggle="collapse"]), ' +
      'a[href^="/dosen"]:not([data-bs-toggle="collapse"]), ' +
      'a[href^="/admin"]:not([data-bs-toggle="collapse"]), ' +
      'a[href^="/dashboard"]:not([data-bs-toggle="collapse"]), ' +
      'a[href="/profil"]:not([data-bs-toggle="collapse"])'
    );

    navLinksToDelay.forEach((link) => {
      link.addEventListener("click", (e) => {
        if (e.defaultPrevented) return;
        const targetUrl = link.getAttribute("href");
        if (!targetUrl || e.ctrlKey || e.metaKey || e.shiftKey || targetUrl === window.location.pathname) {
          return;
        }

        e.preventDefault();
        isNavigating = true;
        saveCollapseStates();

        allSidebarLinks.forEach((el) => el.classList.remove("active"));
        if (link.classList.contains("nav-link-custom")) {
          link.classList.add("active");
        }

        setTimeout(() => {
          window.location.href = targetUrl;
        }, 180);
      });
    });

    if (sidebarMenu) {
      sidebarMenu.querySelectorAll('[data-bs-toggle="collapse"]').forEach((toggleEl) => {
        toggleEl.addEventListener("click", (e) => {
          const targetSelector = toggleEl.getAttribute("data-bs-target") || toggleEl.getAttribute("href");
          const targetEl = targetSelector ? document.querySelector(targetSelector) : null;
          if (!targetEl || typeof bootstrap === "undefined") return;

          const instance = bootstrap.Collapse.getOrCreateInstance(targetEl, { toggle: false });

          if (window.innerWidth >= 768 && htmlEl.classList.contains("sidebar-is-collapsed")) {
            e.preventDefault();
            e.stopPropagation();

            htmlEl.classList.remove("sidebar-is-collapsed");
            persistSidebarCollapsed(false);

            requestAnimationFrame(() => {
              instance.show();
              toggleEl.setAttribute("aria-expanded", "true");
              saveCollapseStates();
            });
          }
        });
      });

      sidebarMenu.querySelectorAll(".collapse").forEach((collapseEl) => {
        collapseEl.addEventListener("show.bs.collapse", (e) => {
          if (isNavigating) e.preventDefault();
        });
        collapseEl.addEventListener("shown.bs.collapse", () => {
          const tog = sidebar.querySelector(`[data-bs-target="#${collapseEl.id}"], a[href="#${collapseEl.id}"]`);
          if (tog) tog.setAttribute("aria-expanded", "true");
          saveCollapseStates();
        });
        collapseEl.addEventListener("hidden.bs.collapse", () => {
          const tog = sidebar.querySelector(`[data-bs-target="#${collapseEl.id}"], a[href="#${collapseEl.id}"]`);
          if (tog) tog.setAttribute("aria-expanded", "false");
          saveCollapseStates();
        });
      });
    }

    document.addEventListener("click", (e) => {
      if (window.innerWidth < 768 && !sidebar.contains(e.target) && sidebarMenu) {
        sidebarMenu.querySelectorAll(".collapse.show").forEach((openCol) => {
          const bsCol = typeof bootstrap !== "undefined" ? bootstrap.Collapse.getInstance(openCol) : null;
          if (bsCol) bsCol.hide();
          else openCol.classList.remove("show");
        });
      }
    });
  }

  setActiveDesktopLink();

  /* ===== Theme Toggle (Desktop & Mobile) ===== */
  const themeToggleBtn = document.getElementById("themeToggle");
  const themeIcon = document.getElementById("themeIcon");
  const themeText = document.getElementById("themeText");
  const mobileThemeBtn = document.getElementById("mobileThemeToggle");
  const mobileThemeIcon = document.getElementById("mobileThemeIcon");
  const mobileThemeText = document.getElementById("mobileThemeText");

  function syncThemeLabel(theme) {
    if (themeText) {
      if (window.innerWidth < 768) {
        themeText.textContent = "Tema";
      } else {
        themeText.textContent = theme === "dark" ? "Light Mode" : "Dark Mode";
      }
    }
  }

  function updateThemeUI(theme) {
    if (theme === "dark") {
      if (themeIcon) themeIcon.className = "bi bi-sun-fill text-warning";
      if (mobileThemeIcon) mobileThemeIcon.className = "bi bi-sun-fill";
      if (mobileThemeText) mobileThemeText.textContent = "Ganti ke Light Mode";
    } else {
      if (themeIcon) themeIcon.className = "bi bi-moon-fill";
      if (mobileThemeIcon) mobileThemeIcon.className = "bi bi-moon-stars-fill";
      if (mobileThemeText) mobileThemeText.textContent = "Aktifkan Dark Mode";
    }
    syncThemeLabel(theme);
  }

  function applyTheme(theme) {
    const nextTheme = theme === "dark" ? "dark" : "light";
    htmlEl.setAttribute("data-bs-theme", nextTheme);
    safeSetStorage(window.localStorage, "theme", nextTheme);
    updateThemeUI(nextTheme);
  }

  function toggleTheme(e) {
    if (e) e.preventDefault();
    const current = htmlEl.getAttribute("data-bs-theme") === "dark" ? "dark" : "light";
    applyTheme(current === "dark" ? "light" : "dark");
  }

  updateThemeUI(htmlEl.getAttribute("data-bs-theme") || "light");
  if (themeToggleBtn) themeToggleBtn.addEventListener("click", toggleTheme);
  if (mobileThemeBtn) mobileThemeBtn.addEventListener("click", toggleTheme);

  /* ===== Pencarian Cepat Topbar Berdasarkan Role (Ctrl + K) ===== */
  const quickMenusByRole = {
    mahasiswa: [
      { label: "Dashboard Beranda", url: "/dashboard/mahasiswa", tag: "Utama" },
      { label: "Pengajuan Pembimbing KP", url: "/mahasiswa/pengajuan", tag: "KP" },
      { label: "Logbook Bimbingan KP", url: "/mahasiswa/logbook", tag: "KP" },
      { label: "Pendaftaran Sidang KP", url: "/mahasiswa/sidang", tag: "KP" },
      { label: "Pengajuan Tugas Akhir (TA)", url: "/mahasiswa/ta/pengajuan", tag: "TA" },
      { label: "Logbook Bimbingan TA", url: "/mahasiswa/ta/logbook", tag: "TA" },
      { label: "Profil & Pengaturan Akun", url: "/profil", tag: "Akun" }
    ],
    dosen: [
      { label: "Dashboard Dosen", url: "/dashboard/dosen", tag: "Utama" },
      { label: "Logbook Bimbingan KP", url: "/dosen/logbook", tag: "KP" },
      { label: "Jadwal Menguji KP", url: "/dosen/jadwal_menguji", tag: "KP" },
      { label: "Pengajuan & Bimbingan TA", url: "/dosen/ta", tag: "TA" },
      { label: "Validasi Logbook TA", url: "/dosen/ta/logbook", tag: "TA" },
      { label: "Jadwal Menguji TA", url: "/dosen/ta/menguji", tag: "TA" },
      { label: "Arsip Bimbingan Mahasiswa", url: "/dosen/arsip", tag: "Arsip" },
      { label: "Profil & Pengaturan Akun", url: "/profil", tag: "Akun" }
    ],
    admin: [
      { label: "Dashboard Admin", url: "/dashboard/admin", tag: "Utama" },
      { label: "Manajemen Pengguna & Akun", url: "/admin/users", tag: "Master" },
      { label: "Plotting & Kuota Pembimbing", url: "/admin/plotting", tag: "KP & TA" },
      { label: "Penjadwalan Sidang & Penguji", url: "/admin/jadwal", tag: "Sidang" },
      { label: "Rekapitulasi & Arsip Nilai", url: "/admin/arsip", tag: "Laporan" },
      { label: "Profil & Pengaturan Akun", url: "/profil", tag: "Akun" }
    ]
  };

  const quickMenus = quickMenusByRole[currentRole] || quickMenusByRole.mahasiswa;
  const searchInput = document.getElementById("topbarQuickSearch");
  const searchResults = document.getElementById("topbarSearchResults");

  function renderQuickResults(keyword) {
    if (!searchResults) return;
    const q = keyword.trim().toLowerCase();
    const filtered = quickMenus.filter(
      (m) => m.label.toLowerCase().includes(q) || m.tag.toLowerCase().includes(q)
    );
    if (filtered.length === 0) {
      searchResults.innerHTML = '<div class="px-3 py-2 small text-muted">Menu tidak ditemukan</div>';
    } else {
      searchResults.innerHTML = filtered
        .map(
          (m) => `<a href="${m.url}" class="search-result-item">
            <span>${m.label}</span>
            <span class="badge bg-primary bg-opacity-10 text-primary">${m.tag}</span>
          </a>`
        )
        .join("");
    }
    searchResults.classList.add("show");
  }

  if (searchInput && searchResults) {
    searchInput.addEventListener("focus", () => renderQuickResults(searchInput.value));
    searchInput.addEventListener("input", () => renderQuickResults(searchInput.value));
    document.addEventListener("click", (e) => {
      if (!searchInput.contains(e.target) && !searchResults.contains(e.target)) {
        searchResults.classList.remove("show");
      }
    });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchInput.focus();
      }
    });
  }

  /* ===== Mobile Bottom Nav & Bottom Sheet (Mahasiswa, Dosen & Admin) ===== */
  const bottomNav = document.getElementById("mobileBottomNav");
  const indicator = document.getElementById("mTabIndicator");
  const backdrop = document.getElementById("mobileSheetBackdrop");
  const sheets = document.querySelectorAll(".mobile-bottom-sheet");
  const tabItems = bottomNav ? bottomNav.querySelectorAll(".m-tab-item") : [];

  function getDefaultTab() {
    if (!bottomNav) return null;
    const path = window.location.pathname;

    if (path.includes("/profil")) {
      return bottomNav.querySelector('[data-tab="akun"]');
    }

    if (currentRole === "dosen") {
      if (path.startsWith("/dosen/ta") || path.startsWith("/dosen/arsip")) {
        return bottomNav.querySelector('[data-tab="ta"]');
      }
      if (path.startsWith("/dosen/logbook") || path.startsWith("/dosen/jadwal_menguji")) {
        return bottomNav.querySelector('[data-tab="kp"]');
      }
      return bottomNav.querySelector('[data-tab="beranda"]');
    }

    if (currentRole === "admin") {
      if (path.startsWith("/admin/users") || path.startsWith("/admin/master")) {
        return bottomNav.querySelector('[data-tab="master"]');
      }
      if (path.startsWith("/admin/")) {
        return bottomNav.querySelector('[data-tab="akademik"]');
      }
      return bottomNav.querySelector('[data-tab="beranda"]');
    }

    if (path.includes("/mahasiswa/ta")) return bottomNav.querySelector('[data-tab="ta"]');
    if (path.includes("/mahasiswa/")) return bottomNav.querySelector('[data-tab="kp"]');
    return bottomNav.querySelector('[data-tab="beranda"]');
  }

  function moveIndicator(tabEl, instant = false) {
    if (!tabEl || !indicator || !bottomNav) return;
    const navRect = bottomNav.getBoundingClientRect();
    const tabRect = tabEl.getBoundingClientRect();
    if (tabRect.width === 0) return;
    const left = (tabRect.left - navRect.left) + (tabRect.width - 28) / 2;
    if (instant) indicator.style.transition = "none";
    indicator.style.transform = `translateX(${left}px)`;
    if (instant) {
      indicator.offsetHeight;
      indicator.style.transition = "";
    }
  }

  function setActiveTab(tabEl, instant = false) {
    tabItems.forEach((t) => t.classList.remove("active"));
    if (tabEl) {
      tabEl.classList.add("active");
      moveIndicator(tabEl, instant);
    }
  }

  function closeAllSheets(restoreDefault = true) {
    sheets.forEach((s) => s.classList.remove("show"));
    if (backdrop) backdrop.classList.remove("show");
    if (restoreDefault) setActiveTab(getDefaultTab(), false);
  }

  if (bottomNav) {
    tabItems.forEach((tab) => {
      tab.addEventListener("click", (e) => {
        if (e.defaultPrevented) return;
        const targetSheetId = tab.getAttribute("data-sheet");
        if (!targetSheetId) {
          closeAllSheets(false);
          setActiveTab(tab, false);
          return;
        }
        e.preventDefault();
        const targetSheet = document.getElementById(targetSheetId);
        const isOpen = targetSheet && targetSheet.classList.contains("show");
        closeAllSheets(false);
        if (!isOpen && targetSheet) {
          targetSheet.classList.add("show");
          if (backdrop) backdrop.classList.add("show");
          setActiveTab(tab, false);
        } else {
          setActiveTab(getDefaultTab(), false);
        }
      });
    });

    if (backdrop) backdrop.addEventListener("click", () => closeAllSheets(true));
    setActiveTab(getDefaultTab(), true);
  }

  window.addEventListener("resize", () => {
    syncThemeLabel(htmlEl.getAttribute("data-bs-theme") || "light");
    if (bottomNav) {
      const active = bottomNav.querySelector(".m-tab-item.active");
      moveIndicator(active || getDefaultTab(), true);
    }
  });
});

/* ===== Popover Notifikasi & Jejak Aktivitas ===== */
document.addEventListener("DOMContentLoaded", () => {
  const wrap = document.getElementById("notifDropdownWrap");
  const bellBtn = document.getElementById("notifBellBtn");
  const popover = document.getElementById("notifPopover");
  const badge = document.getElementById("notifUnreadBadge");
  const listBody = document.getElementById("notifListBody");
  const markAllBtn = document.getElementById("notifMarkAllBtn");

  if (!wrap || !bellBtn || !popover) return;

  const iconMap = {
    acc: { cls: "acc", icon: "bi-check-circle-fill" },
    revisi: { cls: "revisi", icon: "bi-exclamation-triangle-fill" },
    jadwal: { cls: "jadwal", icon: "bi-calendar-check-fill" },
    info: { cls: "info", icon: "bi-info-circle-fill" }
  };

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function loadNotifikasi() {
    try {
      const res = await fetch("/api/notifikasi", {
        cache: "no-store",
        credentials: "same-origin",
        headers: { Accept: "application/json" }
      });
      if (!res.ok) return;
      const data = await res.json();

      if (badge) {
        if (data.unread > 0) {
          badge.textContent = data.unread > 9 ? "9+" : data.unread;
          badge.classList.remove("d-none");
        } else {
          badge.classList.add("d-none");
        }
      }

      if (!listBody) return;
      if (!data.items || data.items.length === 0) {
        listBody.innerHTML = `
          <div class="notif-empty-state">
            <i class="bi bi-bell-slash"></i>
            Belum ada aktivitas baru.
          </div>
        `;
        return;
      }

      listBody.innerHTML = data.items
        .map((item) => {
          const meta = iconMap[item.kategori] || iconMap.info;
          return `
            <a href="${escapeHtml(item.link)}" class="notif-item ${item.is_read ? "" : "is-unread"}" data-notif-id="${item.id}">
              <div class="notif-cat-icon ${meta.cls}">
                <i class="bi ${meta.icon}"></i>
              </div>
              <div class="notif-content">
                <div class="notif-item-title">${escapeHtml(item.judul)}</div>
                <div class="notif-item-msg">${escapeHtml(item.pesan)}</div>
                <div class="notif-item-time">${escapeHtml(item.waktu)}</div>
              </div>
            </a>
          `;
        })
        .join("");

      listBody.querySelectorAll(".notif-item[data-notif-id]").forEach((el) => {
        el.addEventListener("click", function () {
          const id = this.dataset.notifId;
          if (navigator.sendBeacon) {
            navigator.sendBeacon(
              "/api/notifikasi/baca",
              new Blob([JSON.stringify({ id })], { type: "application/json" })
            );
          }
        });
      });
    } catch (err) {
      console.error("Gagal memuat notifikasi:", err);
    }
  }

  bellBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpen = popover.classList.toggle("show");
    bellBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
    if (isOpen) loadNotifikasi();
  });

  document.addEventListener("click", (e) => {
    if (!wrap.contains(e.target)) {
      popover.classList.remove("show");
      bellBtn.setAttribute("aria-expanded", "false");
    }
  });

  if (markAllBtn) {
    markAllBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      await fetch("/api/notifikasi/baca", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({})
      });
      loadNotifikasi();
    });
  }

  loadNotifikasi();
});

