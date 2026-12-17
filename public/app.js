(() => {
  const TOKEN_KEY = "antiunitest_token";
  const THEME_KEY = "antiunitest_theme";
  const GUEST_SRS_KEY = "antiunitest_guest_srs";

  let authToken = localStorage.getItem(TOKEN_KEY) || "";
  let currentUser = null;
  let appSettings = { platform_name: "AntiUniTest", price_uzs: "24990", free_demo_limit: "15" };

  let publicDecks = [];
  let myDecks = [];

  // Active Study State
  let activeDeckData = null; // { deck, topics, cards, has_full_access, demo_limit, locked_count }
  let selectedTopicId = 0;   // 0 = all topics
  let studyMode = "anki";    // anki | quiz | exam | browse
  let studyQueue = [];
  let qIdx = 0;
  let stepCounter = 0;
  let sessionRight = 0;
  let sessionTotal = 0;

  // Anki card state
  let ankiRevealed = false;
  let ankiShowWrong = false;

  // Practice Quiz state
  let quizShuffled = [];
  let quizPicked = new Set();
  let quizChecked = false;

  // Timed Exam state
  let examQuestions = []; // [{ card, opts, picked: Set }]
  let examPos = 0;
  let examTimerSec = 0;
  let examInterval = null;

  // Upload Wizard state
  let pendingUploadFile = null; // { name, base64 }
  let previewTopicsPayload = [];
  let previewFormatName = "auto";

  // Auth modal mode
  let isRegisterMode = false;

  // ------------------------------------------------------------------
  // Utilities
  // ------------------------------------------------------------------
  function $(id) {
    return document.getElementById(id);
  }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtUzs(n) {
    const num = Number(n || 0);
    return num.toLocaleString("en-US") + " so'm";
  }

  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(showToast._tm);
    showToast._tm = setTimeout(() => t.classList.add("hidden"), 3400);
  }

  function shuffle(arr) {
    const a = arr.slice();
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  }

  async function api(path, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    if (authToken) headers["Authorization"] = "Bearer " + authToken;
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const data = await res.json().catch(() => ({ ok: false, error: "Javobni o'qishda xatolik" }));
    return { status: res.status, data };
  }

  // ------------------------------------------------------------------
  // Theme
  // ------------------------------------------------------------------
  function initTheme() {
    if (localStorage.getItem(THEME_KEY) === "light") {
      document.documentElement.classList.add("light");
    }
    $("btnThemeToggle").addEventListener("click", () => {
      document.documentElement.classList.toggle("light");
      localStorage.setItem(
        THEME_KEY,
        document.documentElement.classList.contains("light") ? "light" : "dark"
      );
    });
  }

  // ------------------------------------------------------------------
  // App Initialization & Config
  // ------------------------------------------------------------------
  let pendingReceiptsCount = 0;
  let pendingReceiptDataUrl = "";
  let payPollTimer = null;
  let featuredPromo = null;
  let appliedPromo = null;
  let pendingAutoApplyPromoCode = "";

  async function refreshConfigState() {
    const { data } = await api("/api/config");
    if (data.ok) {
      appSettings = data.settings || appSettings;
      currentUser = data.user || null;
      pendingReceiptsCount = Number(data.pending_receipts_count || 0);
      featuredPromo = data.featured_promo || null;
      if (!currentUser && authToken) {
        authToken = "";
        localStorage.removeItem(TOKEN_KEY);
      }
    }
    applyBrandingAndAuthUI();
  }

  async function bootApp() {
    initTheme();
    await refreshConfigState();
    await Promise.all([loadLibraryDecks(), loadHomeLeaderboard()]);

    const params = new URLSearchParams(window.location.search);
    if (params.get("paid") === "1") {
      showToast("🎉 Tabriklaymiz! To'liq Premium kirish muvaffaqiyatli faollashtirildi!");
      window.history.replaceState({}, "", "/");
    }
    const shareCode = params.get("share");
    if (shareCode) {
      openSharedDeck(shareCode);
    }
  }

  function applyBrandingAndAuthUI() {
    const pName = appSettings.platform_name || "AntiUniTest";
    const basePriceNum = Number(appSettings.price_uzs || 24990);
    const priceFmt = fmtUzs(basePriceNum);
    document.title = `${pName} — Universal Imtihon Bazalari & Anki`;
    $("uiPlatformName").textContent = pName;
    if (!appliedPromo) {
      $("payPriceLabel").textContent = priceFmt;
    }

    const isPaid = Boolean(currentUser && (currentUser.is_paid || currentUser.is_admin));
    const hasActiveFeatured = Boolean(!isPaid && featuredPromo && featuredPromo.remaining > 0);

    const inlinePriceText = hasActiveFeatured
      ? `${fmtUzs(featuredPromo.final_price_uzs)} (${featuredPromo.discount_percent}% chegirma bilan!)`
      : priceFmt;
    document.querySelectorAll(".dyn-price-inline").forEach(el => (el.textContent = inlinePriceText));

    $("badgePremium").classList.toggle("hidden", !isPaid);
    $("btnNavUpgrade").classList.toggle("hidden", isPaid);
    $("btnHeroBuy").classList.toggle("hidden", isPaid);

    if (hasActiveFeatured) {
      $("btnNavUpgrade").textContent = `🔥 ${fmtUzs(featuredPromo.final_price_uzs)} (-${featuredPromo.discount_percent}%)`;
      $("btnHeroBuy").textContent = `💎 To'liq kirish (${fmtUzs(featuredPromo.final_price_uzs)} • -${featuredPromo.discount_percent}%)`;
      $("heroPromoBanner").classList.remove("hidden");
      $("heroPromoText").innerHTML =
        `🔥 <b>MAXSUS AKSIYA:</b> Birinchi <b>${featuredPromo.max_uses} kishiga ${featuredPromo.discount_percent}% chegirma!</b> ` +
        `<s style="color:var(--muted)">${fmtUzs(featuredPromo.original_price_uzs)}</s> ` +
        `<b style="color:var(--green); font-size:15px">${fmtUzs(featuredPromo.final_price_uzs)}</b> · ` +
        `Qoldi: <span class="badge badge-amber">${featuredPromo.remaining} / ${featuredPromo.max_uses} ta joy</span> · ` +
        `Promo-kod: <b><code>${esc(featuredPromo.code)}</code></b>`;
      $("btnHeroApplyPromo").textContent = `🔥 ${featuredPromo.discount_percent}% Chegirma bilan olish →`;
    } else {
      $("btnNavUpgrade").textContent = `💎 ${priceFmt} • Ochish`;
      $("btnHeroBuy").textContent = `💎 To'liq kirish (${priceFmt})`;
      $("heroPromoBanner").classList.add("hidden");
    }

    const isAdmin = Boolean(currentUser && currentUser.is_admin);
    $("btnNavAdmin").classList.toggle("hidden", !isAdmin);
    if (isAdmin) {
      $("btnNavAdmin").textContent = pendingReceiptsCount > 0
        ? `🛡 Admin (${pendingReceiptsCount} chek!)`
        : "🛡 Admin";
    }

    if (currentUser) {
      $("btnNavAuth").textContent = `👤 ${currentUser.full_name} (Chiqish)`;
    } else {
      $("btnNavAuth").textContent = "👤 Kirish";
    }
  }

  function switchMainView(viewName) {
    clearInterval(examInterval);
    $("viewLibrary").classList.toggle("hidden", viewName !== "library");
    $("viewLeaderboard").classList.toggle("hidden", viewName !== "leaderboard");
    $("viewStudy").classList.toggle("hidden", viewName !== "study");
    $("viewAdmin").classList.toggle("hidden", viewName !== "admin");
  }

  // ------------------------------------------------------------------
  // Library & Decks
  // ------------------------------------------------------------------
  async function loadLibraryDecks() {
    const { data } = await api("/api/decks");
    if (!data.ok) return;
    publicDecks = data.public_decks || [];
    myDecks = data.my_decks || [];

    $("pubDecksCount").textContent = `${publicDecks.length} ta baza`;
    $("publicDecksGrid").innerHTML = publicDecks.length
      ? publicDecks.map(d => renderDeckCardHTML(d, false)).join("")
      : `<div class="card" style="color:var(--muted); font-size:13px">Hozircha umumiy bazalar yo'q.</div>`;

    const showMy = Boolean(currentUser && myDecks.length > 0);
    $("myDecksSection").classList.toggle("hidden", !showMy);
    $("myDecksGrid").innerHTML = myDecks.map(d => renderDeckCardHTML(d, true)).join("");

    // Populate Leaderboard Deck Filter dropdown
    const selLb = $("selLbDeckFilter");
    const prevVal = selLb.value;
    selLb.innerHTML = `<option value="">🌍 Umumiy Reyting (Barcha bazalar)</option>` +
      publicDecks.map(d => `<option value="${d.id}">📚 ${esc(d.title)}</option>`).join("") +
      myDecks.map(d => `<option value="${d.id}">📁 ${esc(d.title)}</option>`).join("");
    selLb.value = prevVal;

    document.querySelectorAll("[data-open-deck]").forEach(btn => {
      btn.addEventListener("click", () => openDeck(Number(btn.getAttribute("data-open-deck"))));
    });
    document.querySelectorAll("[data-del-deck]").forEach(btn => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const id = Number(btn.getAttribute("data-del-deck"));
        if (!confirm("Ushbu bazani o'chirmoqchimisiz?")) return;
        const { data: res } = await api(`/api/decks/${id}`, { method: "DELETE" });
        if (res.ok) {
          showToast("Baza o'chirildi.");
          loadLibraryDecks();
        }
      });
    });
  }

  function renderDeckCardHTML(d, isPersonal) {
    const total = Math.max(1, d.total_cards || 1);
    const mast = d.mastered_cards || 0;
    const lrn = d.learning_cards || 0;
    const pctM = Math.round((mast / total) * 100);
    const pctL = Math.round((lrn / total) * 100);

    return `
      <div class="deck-card">
        <div>
          <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; margin-bottom:8px">
            <span class="badge badge-primary">${esc(d.subject || "Umumiy")}</span>
            <span class="badge badge-muted">${d.total_topics} mavzu · ${d.total_cards} savol</span>
          </div>
          <h3 style="font-size:15.5px; font-weight:800; line-height:1.35; margin-bottom:6px">${esc(d.title)}</h3>
          ${d.description ? `<p style="font-size:12px; color:var(--muted)">${esc(d.description)}</p>` : ""}
        </div>

        <div style="display:flex; flex-direction:column; gap:10px">
          <div>
            <div style="display:flex; justify-content:space-between; font-size:11.5px; color:var(--muted); margin-bottom:4px">
              <span>Yodlandi: ${mast}/${d.total_cards}</span>
              <span>${pctM}%</span>
            </div>
            <div class="progress-track">
              <div class="progress-fill-green" style="width:${pctM}%"></div>
              <div class="progress-fill-amber" style="width:${pctL}%"></div>
            </div>
          </div>

          <div style="display:flex; gap:8px">
            <button class="btn btn-primary" style="flex:1" data-open-deck="${d.id}">🚀 Boshlash</button>
            ${(isPersonal || d.can_edit) ? `<button class="btn btn-danger" data-del-deck="${d.id}" title="O'chirish">🗑</button>` : ""}
          </div>
        </div>
      </div>
    `;
  }

  // ------------------------------------------------------------------
  // Leaderboard (Reyting — Kim nechta yodlagani!)
  // ------------------------------------------------------------------
  function rankMedal(r) {
    if (r === 1) return "🥇 1";
    if (r === 2) return "🥈 2";
    if (r === 3) return "🥉 3";
    return `#${r}`;
  }

  async function loadHomeLeaderboard() {
    const { data } = await api("/api/leaderboard");
    if (!data.ok) return;
    const leaders = data.leaders || [];
    const myRank = data.my_rank;

    const myBanner = $("homeMyRankBanner");
    if (myRank) {
      myBanner.classList.remove("hidden");
      myBanner.innerHTML = `Sizning o'rningiz: <b>#${myRank.rank}</b> · Yodlangan: <b>${myRank.mastered} ta</b> (<b>${myRank.xp} XP</b>)`;
    } else if (currentUser) {
      myBanner.classList.remove("hidden");
      myBanner.innerHTML = `Reytingga kirish uchun birinchi kartochkani yodlang! 🚀`;
    } else {
      myBanner.classList.add("hidden");
    }

    const box = $("homeLeaderboardList");
    if (!leaders.length) {
      box.innerHTML = `<div style="font-size:12.5px; color:var(--muted); text-align:center; padding:14px 4px">
        Hozircha reyting bo'sh — birinchi bo'lib savollarni yodlang va 🥇 1-o'ringa chiqing!
      </div>`;
      return;
    }

    box.innerHTML = leaders.slice(0, 7).map(u => `
      <div class="lb-row ${u.is_me ? "me" : ""}">
        <div style="display:flex; align-items:center; gap:8px; min-width:0">
          <span style="font-weight:800; width:34px">${rankMedal(u.rank)}</span>
          <span style="font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis">
            ${esc(u.full_name)} ${u.is_paid ? "💎" : ""}
          </span>
        </div>
        <div style="text-align:right; flex-shrink:0">
          <span class="badge badge-green">${u.mastered} ta</span>
        </div>
      </div>
    `).join("");
  }

  async function openFullLeaderboard(filterDeckId = "") {
    switchMainView("leaderboard");
    if (filterDeckId !== undefined && filterDeckId !== null) {
      $("selLbDeckFilter").value = String(filterDeckId);
    }
    await refreshFullLeaderboard();
  }

  async function refreshFullLeaderboard() {
    const did = $("selLbDeckFilter").value;
    const url = did ? `/api/leaderboard?deck_id=${encodeURIComponent(did)}` : "/api/leaderboard";
    const { data } = await api(url);
    if (!data.ok) return;

    const leaders = data.leaders || [];
    const myRank = data.my_rank;

    const callout = $("lbMyCallout");
    if (myRank) {
      callout.classList.remove("hidden");
      let nextHint = "Siz mutlaq yetakchisiz! 👑";
      if (myRank.rank > 1) {
        const above = leaders[myRank.rank - 2];
        if (above) {
          const need = Math.max(1, above.mastered - myRank.mastered + 1);
          nextHint = `#${above.rank}-o'ringa (${esc(above.full_name)}) chiqish uchun yana <b>${need} ta</b> savol yodlang!`;
        }
      }
      callout.innerHTML = `
        <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; font-size:13.5px">
          <div>🎯 Siz hozir <b>#${myRank.rank}-o'rindasiz</b> — <b>${myRank.mastered} ta</b> savol yodlangan (<b>${myRank.xp} XP</b>)</div>
          <div>${nextHint}</div>
        </div>
      `;
    } else {
      callout.classList.remove("hidden");
      callout.innerHTML = `<div style="font-size:13.5px">🚀 Tizimga kirib savollarni yodlashni boshlang — ismingiz avtomatik Reytingga chiqadi!</div>`;
    }

    // Podium Top 3
    const podium = $("lbPodium");
    if (!leaders.length) {
      podium.innerHTML = "";
      $("lbFullTableBody").innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--muted); padding:24px">Hali hech kim bu bo'limda savol yodlamagan. Birinchi bo'ling!</td></tr>`;
      return;
    }

    podium.innerHTML = leaders.slice(0, 3).map((u, idx) => `
      <div class="podium-card podium-${idx + 1}">
        <div style="font-size:28px; margin-bottom:4px">${idx === 0 ? "🥇" : idx === 1 ? "🥈" : "🥉"}</div>
        <div style="font-weight:800; font-size:15.5px">${esc(u.full_name)} ${u.is_paid ? "💎" : ""}</div>
        <div style="font-size:22px; font-weight:900; color:var(--green); margin:6px 0">${u.mastered} ta yodlangan</div>
        <div style="font-size:12px; color:var(--muted)">${u.learning} ta jarayonda · <b>${u.xp} XP</b></div>
      </div>
    `).join("");

    $("lbFullTableBody").innerHTML = leaders.map(u => `
      <tr style="${u.is_me ? "background:var(--primary-soft); font-weight:700" : ""}">
        <td><b>${rankMedal(u.rank)}</b></td>
        <td>${esc(u.full_name)} ${u.is_paid ? '<span class="badge badge-amber">💎 Premium</span>' : ""} ${u.is_me ? '<span class="badge badge-primary">Siz</span>' : ""}</td>
        <td><span class="badge badge-green" style="font-size:12.5px">✓ ${u.mastered} ta</span></td>
        <td>${u.learning} ta</td>
        <td>${u.decks_studied} ta</td>
        <td><b>${u.xp} XP</b></td>
      </tr>
    `).join("");
  }

  // ------------------------------------------------------------------
  // Open Deck & Study Workspace
  // ------------------------------------------------------------------
  async function openSharedDeck(code) {
    const { data } = await api(`/api/decks/shared?code=${encodeURIComponent(code)}`);
    if (!data.ok) {
      showToast(data.error || "Baza topilmadi");
      return;
    }
    mountDeckWorkspace(data);
  }

  async function openDeck(deckId) {
    const { data } = await api(`/api/decks/${deckId}`);
    if (!data.ok) {
      showToast(data.error || "Bazani ochishda xatolik");
      return;
    }
    mountDeckWorkspace(data);
  }

  function loadGuestSrsForDeck(deckId, cards) {
    if (currentUser) return;
    try {
      const all = JSON.parse(localStorage.getItem(GUEST_SRS_KEY) || "{}");
      const map = all[deckId] || {};
      cards.forEach(c => {
        if (!c.locked && map[c.id]) c.srs = map[c.id];
      });
    } catch (e) {}
  }

  function saveCardSrs(card) {
    if (!activeDeckData) return;
    if (currentUser) {
      api("/api/srs/update", {
        method: "POST",
        body: JSON.stringify({
          card_id: card.id,
          deck_id: activeDeckData.deck.id,
          box: card.srs.box,
          starred: card.srs.star,
          errors: card.srs.err,
          due_step: card.srs.due,
        }),
      });
    } else {
      try {
        const all = JSON.parse(localStorage.getItem(GUEST_SRS_KEY) || "{}");
        all[activeDeckData.deck.id] = all[activeDeckData.deck.id] || {};
        all[activeDeckData.deck.id][card.id] = card.srs;
        localStorage.setItem(GUEST_SRS_KEY, JSON.stringify(all));
      } catch (e) {}
    }
  }

  function mountDeckWorkspace(payload) {
    activeDeckData = payload;
    loadGuestSrsForDeck(payload.deck.id, payload.cards);
    selectedTopicId = 0;
    sessionRight = 0;
    sessionTotal = 0;

    $("studyDeckTitle").textContent = payload.deck.title;
    $("studyDeckSubject").textContent = payload.deck.subject || "Umumiy";
    $("studyDeckMeta").textContent = `${payload.topics.length} ta mavzu · ${payload.cards.length} ta savol · Format: ${payload.deck.source_format}`;

    const showDemo = !payload.has_full_access && payload.locked_count > 0;
    $("demoBanner").classList.toggle("hidden", !showDemo);
    $("demoLimitNum").textContent = payload.demo_limit;
    $("demoLockedNum").textContent = payload.locked_count;

    switchMainView("study");
    renderTopicsSidebar();
    setStudyMode("anki");
  }

  function getTopicTitle(topicId) {
    if (!activeDeckData) return "";
    const t = activeDeckData.topics.find(x => x.id === topicId);
    return t ? t.title : "Mavzu";
  }

  function renderTopicsSidebar() {
    if (!activeDeckData) return;
    const { topics, cards, deck } = activeDeckData;
    $("topicsCountBadge").textContent = `${topics.length} ta`;

    const allMast = cards.filter(c => !c.locked && c.srs.box >= 3).length;
    let html = `
      <button class="topic-item ${selectedTopicId === 0 ? "active" : ""}" data-tid="0">
        <span>📚 Barcha mavzular</span>
        <span class="badge badge-muted">${allMast}/${cards.length}</span>
      </button>
    `;

    topics.forEach(t => {
      const tCards = cards.filter(c => c.topic_id === t.id);
      const allLocked = tCards.length > 0 && tCards.every(c => c.locked);
      const tMast = tCards.filter(c => !c.locked && c.srs.box >= 3).length;
      html += `
        <div style="display:flex; gap:4px; align-items:center">
          <button class="topic-item ${selectedTopicId === t.id ? "active" : ""}" data-tid="${t.id}" style="flex:1">
            <span style="overflow:hidden; text-overflow:ellipsis">${allLocked ? "🔒 " : ""}${esc(t.title)}</span>
            <span class="badge badge-muted">${tMast}/${tCards.length}</span>
          </button>
          ${deck.can_edit ? `<button class="btn btn-outline" style="padding:7px 8px" data-edit-tid="${t.id}" title="Mavzu nomini o'zgartirish">✎</button>` : ""}
        </div>
      `;
    });

    const listEl = $("topicsSidebarList");
    listEl.innerHTML = html;

    listEl.querySelectorAll("[data-tid]").forEach(btn => {
      btn.addEventListener("click", () => {
        selectedTopicId = Number(btn.getAttribute("data-tid"));
        renderTopicsSidebar();
        rebuildStudyQueue();
      });
    });

    listEl.querySelectorAll("[data-edit-tid]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const tid = Number(btn.getAttribute("data-edit-tid"));
        const tObj = activeDeckData.topics.find(x => x.id === tid);
        const nextName = prompt("Mavzu nomini tahrirlang:", tObj ? tObj.title : "");
        if (!nextName || !nextName.trim()) return;
        const { data } = await api(`/api/topics/${tid}`, {
          method: "PATCH",
          body: JSON.stringify({ title: nextName.trim() }),
        });
        if (data.ok && tObj) {
          tObj.title = nextName.trim();
          renderTopicsSidebar();
          renderStudySubView();
          showToast("Mavzu nomi yangilandi!");
        }
      });
    });
  }

  function rebuildStudyQueue() {
    if (!activeDeckData) return;
    let pool = activeDeckData.cards.filter(c => selectedTopicId === 0 || c.topic_id === selectedTopicId);

    // If every card in this topic is locked -> show Paywall Card!
    const unlockedPool = pool.filter(c => !c.locked);
    if (pool.length > 0 && unlockedPool.length === 0) {
      studyQueue = [];
      updateStudyStatsUI([]);
      showLockedPaywallInStudy(true);
      return;
    }
    showLockedPaywallInStudy(false);

    const qType = $("selStudyQueue").value;
    let working = unlockedPool.slice();

    if (qType === "mistakes") {
      working = working.filter(c => c.srs.err > 0 || (c.srs.box >= 0 && c.srs.box < 2));
    } else if (qType === "starred") {
      working = working.filter(c => c.srs.star);
    } else if (qType === "unmastered") {
      working = working.filter(c => c.srs.box < 3);
    }

    if (qType === "srs") {
      working.sort((a, b) => {
        const rank = s => {
          if (s.box >= 0 && s.box < 3 && s.due <= stepCounter) return 0;
          if (s.box === -1) return 1;
          if (s.box < 3) return 2;
          return 3;
        };
        const ra = rank(a.srs), rb = rank(b.srs);
        if (ra !== rb) return ra - rb;
        if (a.srs.due !== b.srs.due) return a.srs.due - b.srs.due;
        return a.pos - b.pos;
      });
    } else if (qType === "random") {
      working = shuffle(working);
    } else {
      working.sort((a, b) => a.pos - b.pos);
    }

    studyQueue = working;
    qIdx = 0;
    updateStudyStatsUI(unlockedPool);
    renderStudySubView();
  }

  function showLockedPaywallInStudy(isLocked) {
    $("studyLockedCard").classList.toggle("hidden", !isLocked);
    if (isLocked) {
      $("subAnki").classList.add("hidden");
      $("subQuiz").classList.add("hidden");
      $("subExam").classList.add("hidden");
      $("subBrowse").classList.add("hidden");
    } else {
      $("subAnki").classList.toggle("hidden", studyMode !== "anki");
      $("subQuiz").classList.toggle("hidden", studyMode !== "quiz");
      $("subExam").classList.toggle("hidden", studyMode !== "exam");
      $("subBrowse").classList.toggle("hidden", studyMode !== "browse");
    }
  }

  function updateStudyStatsUI(poolRef) {
    if (!activeDeckData) return;
    const pool = poolRef || activeDeckData.cards.filter(c => !c.locked && (selectedTopicId === 0 || c.topic_id === selectedTopicId));
    let cNew = 0, cLearn = 0, cMast = 0, cStar = 0;
    pool.forEach(c => {
      if (c.srs.box === -1) cNew++;
      else if (c.srs.box >= 3) cMast++;
      else cLearn++;
      if (c.srs.star || c.srs.err > 0) cStar++;
    });

    $("stNew").textContent = cNew;
    $("stLearn").textContent = cLearn;
    $("stMast").textContent = cMast;
    $("stStar").textContent = cStar;

    const tot = Math.max(1, pool.length);
    const pM = Math.round((cMast / tot) * 100);
    const pL = Math.round((cLearn / tot) * 100);
    $("barMast").style.width = pM + "%";
    $("barLearn").style.width = pL + "%";
    $("stProgressText").textContent = `O'zlashtirish: ${cMast} / ${pool.length} yodlandi (${pM}%)`;
    $("stAccuracyText").textContent = sessionTotal > 0
      ? `Sessiya aniqligi: ${sessionRight}/${sessionTotal} (${Math.round((sessionRight / sessionTotal) * 100)}%)`
      : "Sessiya aniqligi: —";
  }

  function setStudyMode(mode) {
    clearInterval(examInterval);
    studyMode = mode;
    document.querySelectorAll("[data-smode]").forEach(b => {
      b.classList.toggle("active", b.getAttribute("data-smode") === mode);
    });
    rebuildStudyQueue();
  }

  function currentStudyCard() {
    if (!studyQueue.length) return null;
    if (qIdx < 0) qIdx = 0;
    if (qIdx >= studyQueue.length) qIdx = 0;
    return studyQueue[qIdx];
  }

  function renderStudySubView() {
    if (!$("studyLockedCard").classList.contains("hidden")) return;
    if (studyMode === "anki") renderAnkiCard();
    else if (studyMode === "quiz") renderPracticeQuiz();
    else if (studyMode === "exam") renderExamSetup();
    else renderStudyBrowse();
  }

  // ------------------------------------------------------------------
  // SUB-MODE A: ANKI FLASHCARD
  // ------------------------------------------------------------------
  function renderAnkiCard() {
    const card = currentStudyCard();
    $("ankiEmptyState").classList.toggle("hidden", Boolean(card));
    $("ankiActiveBody").classList.toggle("hidden", !card);
    if (!card) return;

    ankiRevealed = false;
    ankiShowWrong = false;

    const showHint = $("chkHintCount").checked;
    $("ankiPosBadge").textContent = `#${card.pos} (${qIdx + 1}/${studyQueue.length})`;
    $("ankiTopicBadge").textContent = getTopicTitle(card.topic_id);
    $("ankiAnsCountBadge").classList.toggle("hidden", !showHint);
    $("ankiAnsCountBadge").textContent = `${card.c.length} ta to'g'ri javob`;

    const stMap = {
      "-1": ["🆕 Yangi", "badge-muted"],
      "0": ["🔥 Qiyin", "badge-rose"],
      "1": ["⏳ Jarayonda", "badge-amber"],
      "2": ["⏳ Jarayonda", "badge-amber"],
      "3": ["✅ Yodlangan", "badge-green"],
    };
    const [stTxt, stCls] = stMap[String(Math.min(3, card.srs.box))] || stMap["-1"];
    $("ankiStateBadge").className = `badge ${stCls}`;
    $("ankiStateBadge").textContent = stTxt;

    $("btnAnkiStar").textContent = card.srs.star ? "⭐ Saqlangan" : "☆ Saqlash";
    $("ankiQText").textContent = card.q;

    $("ankiFrontBtnWrap").classList.remove("hidden");
    $("ankiBackWrap").classList.add("hidden");

    $("ankiCorrectBox").innerHTML = card.c.map(a => `
      <div class="ans-correct"><span style="color:var(--green); font-weight:900">+</span><span>${esc(a)}</span></div>
    `).join("");

    if (card.n) {
      $("ankiNoteAlert").textContent = card.n;
      $("ankiNoteAlert").classList.remove("hidden");
    } else {
      $("ankiNoteAlert").classList.add("hidden");
    }

    $("ankiWrongBox").classList.add("hidden");
    $("ankiExplainBox").innerHTML = card.x ? explainHTML(card.x) : "";
    $("btnAnkiToggleWrong").textContent = `Noto'g'ri variantlarni ko'rish (- ${card.w.length} ta)`;
    $("ankiWrongBox").innerHTML = card.w.map(a => `
      <div class="ans-wrong"><span style="color:var(--rose); font-weight:900">−</span><span>${esc(a)}</span></div>
    `).join("");
  }

  function explainHTML(x) {
    const wrongList = (x.wrong || []).map(w => `<li style="margin-bottom:3px">${esc(w)}</li>`).join("");
    return `
      <div style="border:1px solid var(--primary); background:var(--primary-soft); border-radius:12px; padding:13px 15px; font-size:13.5px; display:flex; flex-direction:column; gap:9px">
        <div style="font-size:11.5px; font-weight:800; color:var(--primary)">💡 NIMA UCHUN VA OSON YODLASH LOGIKASI</div>
        <div><b>Nega aynan shu javob:</b> ${esc(x.why)}</div>
        ${x.mnemonic ? `<div style="padding:9px 11px; border-radius:9px; background:var(--green-soft); border:1px solid rgba(16,185,129,0.4)"><b>🧠 Oson yodlash (Assotsiatsiya):</b> ${esc(x.mnemonic)}</div>` : ""}
        ${wrongList ? `<div style="color:var(--muted); font-size:12.5px"><b>Chalg'ituvchi variantlar nega xato:</b><ul style="margin:5px 0 0 18px">${wrongList}</ul></div>` : ""}
      </div>`;
  }

  async function requestCardExplanation(boxId, card) {
    const box = $(boxId);
    if (!box || !card) return;
    box.innerHTML = `<div style="padding:11px 14px; border-radius:11px; border:1px dashed var(--primary); background:var(--primary-soft); font-size:12.5px">⏳ AI ushbu savol uchun yodlash logikasini tayyorlamoqda...</div>`;
    const { data } = await api("/api/cards/explain", { method: "POST", body: JSON.stringify({ card_id: card.id }) });
    if (data.ok && data.x) {
      card.x = data.x;
      if (currentStudyCard() === card) box.innerHTML = explainHTML(card.x);
    } else {
      box.innerHTML = `<button class="btn btn-outline" data-explain-retry>💡 Yodlash logikasini yuklash</button>`;
      const rb = box.querySelector("[data-explain-retry]");
      if (rb) rb.addEventListener("click", () => requestCardExplanation(boxId, card));
    }
  }

  function renderExplainBox(boxId, card, autoFetch = false) {
    const box = $(boxId);
    if (!box) return;
    if (!card) { box.innerHTML = ""; return; }
    if (card.x) { box.innerHTML = explainHTML(card.x); return; }
    if (!currentUser) {
      box.innerHTML = `<div style="font-size:12.5px; color:var(--muted)">💡 Tushuntirish va oson yodlash logikasini ko'rish uchun tizimga kiring.</div>`;
      return;
    }
    if (autoFetch) {
      requestCardExplanation(boxId, card);
      return;
    }
    box.innerHTML = `<button class="btn btn-outline" data-explain-btn>💡 Nega shunday? Oson yodlash</button>`;
    box.querySelector("[data-explain-btn]").addEventListener("click", () => requestCardExplanation(boxId, card));
  }

  function revealAnkiCard() {
    if (ankiRevealed) return;
    ankiRevealed = true;
    $("ankiFrontBtnWrap").classList.add("hidden");
    $("ankiBackWrap").classList.remove("hidden");
    renderExplainBox("ankiExplainBox", currentStudyCard(), true);
  }

  function gradeAnkiCard(grade) {
    const card = currentStudyCard();
    if (!card) return;
    stepCounter++;
    sessionTotal++;

    if (grade === 0) {
      card.srs.box = 0;
      card.srs.err = (card.srs.err || 0) + 1;
      card.srs.due = stepCounter + 3;
      const target = Math.min(studyQueue.length, qIdx + 4);
      studyQueue.splice(target, 0, card);
    } else if (grade === 1) {
      card.srs.box = 1;
      card.srs.due = stepCounter + 6;
      sessionRight++;
    } else if (grade === 2) {
      card.srs.box = Math.min(3, Math.max(1, card.srs.box) + 1);
      card.srs.due = stepCounter + (card.srs.box >= 3 ? 30 : 12);
      sessionRight++;
    } else {
      card.srs.box = 3;
      card.srs.err = 0;
      card.srs.due = stepCounter + 50;
      sessionRight++;
    }

    saveCardSrs(card);
    renderTopicsSidebar();
    updateStudyStatsUI();

    qIdx++;
    if (qIdx >= studyQueue.length) rebuildStudyQueue();
    else renderAnkiCard();
  }

  // ------------------------------------------------------------------
  // SUB-MODE B: PRACTICE QUIZ (SHUFFLED)
  // ------------------------------------------------------------------
  function renderPracticeQuiz() {
    const card = currentStudyCard();
    if (!card) {
      $("quizQText").textContent = "Tanlangan filtr bo'yicha savollar qolmadi.";
      $("quizOptsList").innerHTML = "";
      return;
    }

    quizChecked = false;
    quizPicked.clear();

    const showHint = $("chkHintCount").checked;
    $("quizPosBadge").textContent = `#${card.pos} (${qIdx + 1}/${studyQueue.length})`;
    $("quizTopicBadge").textContent = getTopicTitle(card.topic_id);
    $("quizHintBadge").textContent = showHint
      ? `${card.c.length} ta to'g'ri javobni belgilang`
      : "Barcha to'g'ri javoblarni belgilang";
    $("btnQuizStar").textContent = card.srs.star ? "⭐ Saqlangan" : "☆ Saqlash";

    $("quizQText").textContent = card.q;
    $("quizFeedbackBox").classList.add("hidden");
    $("quizExplainBox").innerHTML = "";
    $("btnQuizCheck").classList.remove("hidden");
    $("btnQuizNext").classList.add("hidden");

    quizShuffled = shuffle([
      ...card.c.map(t => ({ text: t, ok: true })),
      ...card.w.map(t => ({ text: t, ok: false })),
    ]);
    drawPracticeQuizOptions();
  }

  function drawPracticeQuizOptions() {
    const card = currentStudyCard();
    if (!card) return;
    const singleChoice = $("chkHintCount").checked && card.c.length === 1;

    $("quizOptsList").innerHTML = quizShuffled.map((opt, idx) => {
      const picked = quizPicked.has(idx);
      let cls = "";
      let keyLabel = idx + 1;
      let statusRight = "";

      if (!quizChecked && picked) {
        cls = "picked";
        keyLabel = "✓";
      } else if (quizChecked) {
        if (opt.ok && picked) {
          cls = "right-picked";
          keyLabel = "+";
          statusRight = `<span style="margin-left:auto; font-size:12px; color:var(--green)">To'g'ri ✓</span>`;
        } else if (opt.ok && !picked) {
          cls = "right-missed";
          keyLabel = "+";
          statusRight = `<span style="margin-left:auto; font-size:12px; color:var(--amber)">Qolib ketdi!</span>`;
        } else if (!opt.ok && picked) {
          cls = "wrong-picked";
          keyLabel = "−";
          statusRight = `<span style="margin-left:auto; font-size:12px; color:var(--rose)">Xato ✕</span>`;
        }
      }

      return `
        <button class="quiz-option ${cls}" data-qopt="${idx}">
          <span class="opt-key">${keyLabel}</span>
          <span>${esc(opt.text)}</span>
          ${statusRight}
        </button>
      `;
    }).join("");

    $("quizOptsList").querySelectorAll("[data-qopt]").forEach(btn => {
      btn.addEventListener("click", () => {
        if (quizChecked) return;
        const idx = Number(btn.getAttribute("data-qopt"));
        if (singleChoice) {
          quizPicked.clear();
          quizPicked.add(idx);
        } else {
          if (quizPicked.has(idx)) quizPicked.delete(idx);
          else quizPicked.add(idx);
        }
        drawPracticeQuizOptions();
      });
    });
  }

  function checkPracticeQuiz() {
    if (quizChecked || !currentStudyCard() || quizPicked.size === 0) return;
    quizChecked = true;
    const card = currentStudyCard();
    stepCounter++;
    sessionTotal++;

    const perfect = quizShuffled.every((opt, idx) => opt.ok === quizPicked.has(idx));
    const fb = $("quizFeedbackBox");
    fb.classList.remove("hidden");

    if (perfect) {
      sessionRight++;
      card.srs.box = Math.min(3, card.srs.box < 0 ? 1 : card.srs.box + 1);
      card.srs.due = stepCounter + 20;
      fb.style.background = "var(--green-soft)";
      fb.style.border = "1px solid var(--green)";
      fb.innerHTML = `<b style="color:var(--green)">✓ 100% To'g'ri! (+XP Reytingga qo'shildi)</b>`;
    } else {
      card.srs.box = 0;
      card.srs.err = (card.srs.err || 0) + 1;
      card.srs.due = stepCounter + 3;
      const target = Math.min(studyQueue.length, qIdx + 4);
      studyQueue.splice(target, 0, card);
      fb.style.background = "var(--rose-soft)";
      fb.style.border = "1px solid var(--rose)";
      fb.innerHTML = `<b style="color:var(--rose)">✕ Xato — savol Qiyin/Xatolar ro'yxatiga tushdi va qayta so'raladi.</b>`;
    }

    saveCardSrs(card);
    renderTopicsSidebar();
    updateStudyStatsUI();
    drawPracticeQuizOptions();
    renderExplainBox("quizExplainBox", card, true);

    $("btnQuizCheck").classList.add("hidden");
    $("btnQuizNext").classList.remove("hidden");
  }

  // ------------------------------------------------------------------
  // SUB-MODE C: TIMED EXAM SIMULATOR (15 / 25 / 50)
  // ------------------------------------------------------------------
  function renderExamSetup() {
    clearInterval(examInterval);
    $("examSetupView").classList.remove("hidden");
    $("examActiveView").classList.add("hidden");
    $("examResultView").classList.add("hidden");
  }

  function startTimedExam(count) {
    if (!activeDeckData) return;
    if (count > activeDeckData.demo_limit && !activeDeckData.has_full_access) {
      openPayModal();
      return;
    }
    const unlocked = activeDeckData.cards.filter(c => !c.locked && (selectedTopicId === 0 || c.topic_id === selectedTopicId));
    if (!unlocked.length) {
      openPayModal();
      return;
    }

    const chosen = shuffle(unlocked).slice(0, Math.min(count, unlocked.length));
    examQuestions = chosen.map(c => ({
      card: c,
      opts: shuffle([...c.c.map(t => ({ text: t, ok: true })), ...c.w.map(t => ({ text: t, ok: false }))]),
      picked: new Set(),
    }));
    examPos = 0;
    examTimerSec = examQuestions.length * 60;

    $("examSetupView").classList.add("hidden");
    $("examResultView").classList.add("hidden");
    $("examActiveView").classList.remove("hidden");

    clearInterval(examInterval);
    examInterval = setInterval(() => {
      examTimerSec--;
      if (examTimerSec <= 0) {
        finishTimedExam();
        return;
      }
      const m = String(Math.floor(examTimerSec / 60)).padStart(2, "0");
      const s = String(examTimerSec % 60).padStart(2, "0");
      $("examTimerBadge").textContent = `⏱ ${m}:${s}`;
    }, 1000);

    drawExamQuestion();
  }

  function drawExamQuestion() {
    const item = examQuestions[examPos];
    if (!item) return;
    $("examProgressBadge").textContent = `Savol: ${examPos + 1} / ${examQuestions.length} (${item.card.c.length} ta to'g'ri javob)`;
    $("examQText").textContent = item.card.q;

    const single = item.card.c.length === 1;
    $("examOptsList").innerHTML = item.opts.map((o, idx) => `
      <button class="quiz-option ${item.picked.has(idx) ? "picked" : ""}" data-eopt="${idx}">
        <span class="opt-key">${item.picked.has(idx) ? "✓" : idx + 1}</span>
        <span>${esc(o.text)}</span>
      </button>
    `).join("");

    $("examOptsList").querySelectorAll("[data-eopt]").forEach(btn => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-eopt"));
        if (single) {
          item.picked.clear();
          item.picked.add(idx);
        } else {
          if (item.picked.has(idx)) item.picked.delete(idx);
          else item.picked.add(idx);
        }
        drawExamQuestion();
      });
    });
  }

  function finishTimedExam() {
    clearInterval(examInterval);
    let correctCount = 0;
    const mistakes = [];

    examQuestions.forEach((item, i) => {
      const ok = item.opts.length > 0 && item.opts.every((o, idx) => o.ok === item.picked.has(idx)) && item.picked.size > 0;
      if (ok) {
        correctCount++;
      } else {
        mistakes.push({ num: i + 1, item });
        item.card.srs.box = 0;
        item.card.srs.err = (item.card.srs.err || 0) + 1;
        saveCardSrs(item.card);
      }
    });

    const total = Math.max(1, examQuestions.length);
    const pct = Math.round((correctCount / total) * 100);
    const grade = pct >= 86 ? "5 (A'lo)" : pct >= 71 ? "4 (Yaxshi)" : pct >= 56 ? "3 (Qoniqarli)" : "2 (Yiqildi)";

    $("examActiveView").classList.add("hidden");
    const resEl = $("examResultView");
    resEl.classList.remove("hidden");
    resEl.innerHTML = `
      <div style="text-align:center; padding:18px; border-radius:14px; background:var(--bg); border:1px solid var(--border)">
        <div style="font-size:13px; color:var(--muted)">Imtihon yakunlandi! Natijangiz:</div>
        <div style="font-size:32px; font-weight:900; color:var(--green); margin:6px 0">${correctCount} / ${examQuestions.length} (${pct}%)</div>
        <div style="font-size:15px; font-weight:700">Baho: ${grade}</div>
        <button class="btn btn-primary" style="margin-top:12px" id="btnRetryExam">↺ Qayta topshirish</button>
      </div>
      ${mistakes.length ? `<h4 style="font-size:15px; font-weight:800">Xato qilingan savollar tahlili (${mistakes.length} ta):</h4>` : ""}
      ${mistakes.map(m => `
        <div style="padding:14px; border-radius:12px; background:var(--bg); border:1px solid var(--border)">
          <div style="font-weight:700; margin-bottom:6px">#${m.num}. ${esc(m.item.card.q)}</div>
          ${m.item.card.c.map(a => `<div style="font-size:13px; color:var(--green); font-weight:600">+ ${esc(a)}</div>`).join("")}
          ${m.item.card.x ? `<div style="margin-top:8px; font-size:12.5px; color:var(--muted)"><b>🧠 Yodlash:</b> ${esc(m.item.card.x.mnemonic || m.item.card.x.why)}</div>` : ""}
        </div>
      `).join("")}
    `;
    const retryBtn = $("btnRetryExam");
    if (retryBtn) retryBtn.addEventListener("click", renderExamSetup);
    updateStudyStatsUI();
  }

  // ------------------------------------------------------------------
  // SUB-MODE D: BROWSE & SEARCH
  // ------------------------------------------------------------------
  function renderStudyBrowse() {
    if (!activeDeckData) return;
    const q = $("inpStudySearch").value.trim().toLowerCase();
    const showWrong = $("chkStudyShowWrong").checked;
    let list = activeDeckData.cards.filter(c => !c.locked && (selectedTopicId === 0 || c.topic_id === selectedTopicId));

    if (q) {
      list = list.filter(c =>
        c.q.toLowerCase().includes(q) ||
        c.c.some(a => a.toLowerCase().includes(q)) ||
        c.w.some(a => a.toLowerCase().includes(q))
      );
    }

    $("studyBrowseList").innerHTML = list.map(c => `
      <div style="padding:14px; border-radius:12px; background:var(--bg); border:1px solid var(--border)">
        <div style="display:flex; justify-content:space-between; margin-bottom:6px">
          <span class="badge badge-muted">#${c.pos} · ${esc(getTopicTitle(c.topic_id))}</span>
        </div>
        <div style="font-weight:700; font-size:14.5px; margin-bottom:8px">${esc(c.q)}</div>
        ${c.c.map(a => `<div style="font-size:13px; color:var(--green); font-weight:600">+ ${esc(a)}</div>`).join("")}
        ${showWrong ? c.w.map(a => `<div style="font-size:12.5px; color:var(--muted)">− ${esc(a)}</div>`).join("") : ""}
        ${c.x ? `<div style="margin-top:8px; padding:8px 11px; border-radius:9px; background:var(--primary-soft); font-size:12.5px"><b>💡 Nega:</b> ${esc(c.x.why)}${c.x.mnemonic ? `<br><b>🧠 Oson yodlash:</b> ${esc(c.x.mnemonic)}` : ""}</div>` : ""}
      </div>
    `).join("") || `<div style="color:var(--muted); font-size:13px">Hech narsa topilmadi.</div>`;
  }

  // ------------------------------------------------------------------
  // Universal Baza Upload Wizard
  // ------------------------------------------------------------------
  function openUploadModal() {
    if (!currentUser) {
      openAuthModal(true);
      showToast("Baza yuklash uchun ism va telefoningiz bilan 3 soniyada ro'yxatdan o'ting!");
      return;
    }
    pendingUploadFile = null;
    $("inpBazaFile").value = "";
    $("inpRawBaza").value = "";
    $("dropZoneLabel").textContent = ".docx yoki .txt faylni shu yerga tashlang yoki bosing";
    $("upErr1").classList.add("hidden");
    $("upStep1").classList.remove("hidden");
    $("upStep2").classList.add("hidden");
    $("modalUpload").classList.remove("hidden");
  }

  function handleFileChosen(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      pendingUploadFile = { name: file.name, base64: reader.result };
      $("dropZoneLabel").textContent = `✓ Tanlandi: ${file.name}`;
      if (!$("inpDeckTitle").value) {
        $("inpDeckTitle").value = file.name.replace(/\.(docx|txt)$/i, "");
      }
    };
    reader.readAsDataURL(file);
  }

  async function analyzeUploadedBaza() {
    const rawText = $("inpRawBaza").value.trim();
    if (!pendingUploadFile && !rawText) {
      $("upErr1").textContent = "Iltimos, .docx / .txt fayl tanlang yoki test matnini joylang.";
      $("upErr1").classList.remove("hidden");
      return;
    }

    $("upErr1").classList.add("hidden");
    const btn = $("btnAnalyzeBaza");
    btn.disabled = true;
    btn.textContent = "⏳ Tahlil qilinmoqda...";

    const { data } = await api("/api/baza/preview", {
      method: "POST",
      body: JSON.stringify({
        filename: pendingUploadFile ? pendingUploadFile.name : "matn_baza.txt",
        content_base64: pendingUploadFile ? pendingUploadFile.base64 : null,
        raw_text: pendingUploadFile ? null : rawText,
        topic_mode: $("selTopicMode").value,
        chunk_size: 30,
        assume_first: $("chkAssumeFirst").checked,
      }),
    });

    btn.disabled = false;
    btn.textContent = "🔍 Tahlil qilish va Mavzularga ajratish →";

    if (!data.ok) {
      $("upErr1").textContent = data.error || "Tahlil qilishda xatolik.";
      $("upErr1").classList.remove("hidden");
      return;
    }

    previewTopicsPayload = data.topics || [];
    previewFormatName = data.format || "auto";

    $("upPreviewSummary").innerHTML = `
      <b>✓ Muvaffaqiyatli o'qildi!</b> Format: <b>${esc(data.format)}</b> ·
      Jami <b>${data.stats.total} ta</b> savol (shundan <b>${data.stats.multi_answer} tasi</b> ko'p javobli) ·
      <b>${previewTopicsPayload.length} ta</b> mavzuga ajratildi.
    `;

    if (!$("inpDeckTitle").value) {
      $("inpDeckTitle").value = pendingUploadFile
        ? pendingUploadFile.name.replace(/\.(docx|txt)$/i, "")
        : "Mening yangi bazam";
    }
    $("admPublicToggleWrap").classList.toggle("hidden", !(currentUser && currentUser.is_admin));

    $("upTopicsPreviewList").innerHTML = previewTopicsPayload.map((t, idx) => `
      <div style="display:flex; align-items:center; gap:8px">
        <input class="input up-topic-inp" data-tidx="${idx}" value="${esc(t.title)}" />
        <span class="badge badge-muted" style="flex-shrink:0">${t.cards.length} savol</span>
      </div>
    `).join("");

    $("upStep1").classList.add("hidden");
    $("upStep2").classList.remove("hidden");
  }

  async function saveAnalyzedBaza() {
    document.querySelectorAll(".up-topic-inp").forEach(inp => {
      const idx = Number(inp.getAttribute("data-tidx"));
      if (previewTopicsPayload[idx] && inp.value.trim()) {
        previewTopicsPayload[idx].title = inp.value.trim();
      }
    });

    const btn = $("btnSaveDeckFinal");
    btn.disabled = true;
    btn.textContent = "⏳ Saqlanmoqda...";

    const { data } = await api("/api/baza/save", {
      method: "POST",
      body: JSON.stringify({
        title: $("inpDeckTitle").value.trim() || "Mening bazam",
        subject: $("inpDeckSubject").value.trim() || "Umumiy",
        format: previewFormatName,
        is_public: currentUser && currentUser.is_admin ? $("chkMakePublic").checked : false,
        topics: previewTopicsPayload,
      }),
    });

    btn.disabled = false;
    btn.textContent = "✓ Saqlash va Yodlashni boshlash";

    if (!data.ok) {
      showToast(data.error || "Saqlashda xatolik");
      return;
    }

    $("modalUpload").classList.add("hidden");
    showToast("🎉 Baza saqlandi va mavzularga ajratildi!");
    await loadLibraryDecks();
    openDeck(data.deck.id);
  }

  // ------------------------------------------------------------------
  // Auth Modal
  // ------------------------------------------------------------------
  function openAuthModal(registerDefault = false) {
    isRegisterMode = registerDefault;
    syncAuthTabs();
    $("authErr").classList.add("hidden");
    $("modalAuth").classList.remove("hidden");
  }

  function syncAuthTabs() {
    $("tabAuthLogin").classList.toggle("active", !isRegisterMode);
    $("tabAuthReg").classList.toggle("active", isRegisterMode);
    $("authNameWrap").classList.toggle("hidden", !isRegisterMode);
    $("authModalTitle").textContent = isRegisterMode ? "Ro'yxatdan o'tish" : "Tizimga kirish";
  }

  async function submitAuth() {
    const phone = $("inpAuthPhone").value.trim();
    const password = $("inpAuthPass").value;
    const full_name = $("inpAuthName").value.trim();

    const url = isRegisterMode ? "/api/auth/register" : "/api/auth/login";
    const { data } = await api(url, {
      method: "POST",
      body: JSON.stringify({ phone, password, full_name }),
    });

    if (!data.ok) {
      $("authErr").textContent = data.error || "Xatolik yuz berdi";
      $("authErr").classList.remove("hidden");
      return;
    }

    authToken = data.token;
    localStorage.setItem(TOKEN_KEY, authToken);
    currentUser = data.user;
    $("modalAuth").classList.add("hidden");
    applyBrandingAndAuthUI();
    showToast(`Xush kelibsiz, ${currentUser.full_name}!`);
    await Promise.all([loadLibraryDecks(), loadHomeLeaderboard()]);
    if (activeDeckData) openDeck(activeDeckData.deck.id);
    if (pendingAutoApplyPromoCode) {
      const autoCode = pendingAutoApplyPromoCode;
      pendingAutoApplyPromoCode = "";
      openPayModal(autoCode);
    }
  }

  // ------------------------------------------------------------------
  // Payment Modal (Card Transfer 9860... + Receipt Upload + Auto Poll + Promo)
  // ------------------------------------------------------------------
  function renderPayRequestBanner(reqObj) {
    const b = $("payReqStatusBanner");
    if (!reqObj) {
      b.classList.add("hidden");
      return;
    }
    if (reqObj.status === "pending") {
      b.classList.remove("hidden");
      b.style.background = "var(--amber-soft)";
      b.style.border = "1px solid var(--amber)";
      b.innerHTML = `<b>⏳ Chekingiz yuborilgan va ko'rib chiqilmoqda!</b><br><span style="font-size:12px">Admin tasdiqlashi bilan shu sahifaning o'zida Premium avtomatik yonadi (yangilash shart emas).</span>`;
      startPaymentStatusPoll();
    } else if (reqObj.status === "rejected") {
      b.classList.remove("hidden");
      b.style.background = "var(--rose-soft)";
      b.style.border = "1px solid var(--rose)";
      b.innerHTML = `<b style="color:var(--rose)">✕ Oldingi chek tasdiqlanmadi:</b> ${esc(reqObj.admin_note || "Iltimos, to'g'ri to'lov chekini qayta yuklang.")}`;
    } else {
      b.classList.add("hidden");
    }
  }

  function renderModalPayPricing(basePriceUzs) {
    const priceLabel = $("payPriceLabel");
    const box = $("modalFeaturedPromoBox");
    const txt = $("modalFeaturedPromoText");
    const btnQuick = $("btnModalQuickApplyPromo");

    if (appliedPromo) {
      priceLabel.innerHTML =
        `<s style="font-size:13px; color:var(--muted); font-weight:600; margin-right:6px">${fmtUzs(appliedPromo.original_price_uzs)}</s>` +
        `${fmtUzs(appliedPromo.final_price_uzs)}`;
      box.classList.remove("hidden");
      box.style.background = "var(--green-soft)";
      box.style.border = "1.5px solid var(--green)";
      txt.innerHTML =
        `✅ <b><code>${esc(appliedPromo.code)}</code> (-${appliedPromo.discount_percent}%)</b> chegirma qo'llandi! ` +
        `Endi kartaga atigi <b>${fmtUzs(appliedPromo.final_price_uzs)}</b> o'tkazib chek yuklang.`;
      btnQuick.classList.add("hidden");
      return;
    }

    priceLabel.textContent = fmtUzs(basePriceUzs);
    if (featuredPromo && featuredPromo.remaining > 0) {
      box.classList.remove("hidden");
      box.style.background = "var(--amber-soft)";
      box.style.border = "1.5px solid var(--amber)";
      txt.innerHTML =
        `🔥 <b>Birinchi ${featuredPromo.max_uses} kishiga ${featuredPromo.discount_percent}% chegirma!</b> ` +
        `(Qoldi: <b>${featuredPromo.remaining}/${featuredPromo.max_uses} joy</b>) · ` +
        `Narxi: <b>${fmtUzs(featuredPromo.final_price_uzs)}</b>`;
      btnQuick.textContent = `🔥 ${featuredPromo.discount_percent}% Chegirmani qo'llash (${featuredPromo.code})`;
      btnQuick.classList.remove("hidden");
    } else {
      box.classList.add("hidden");
    }
  }

  function startPaymentStatusPoll() {
    clearInterval(payPollTimer);
    payPollTimer = setInterval(async () => {
      if (!currentUser || currentUser.is_paid) {
        clearInterval(payPollTimer);
        return;
      }
      const { data } = await api("/api/payments/my-status");
      if (!data.ok) return;
      if (data.is_paid) {
        clearInterval(payPollTimer);
        currentUser.is_paid = 1;
        applyBrandingAndAuthUI();
        $("modalPay").classList.add("hidden");
        showToast("🎉 To'lovingiz tasdiqlandi! To'liq Premium kirish ochildi!");
        if (activeDeckData) openDeck(activeDeckData.deck.id);
      } else if (data.latest_request && data.latest_request.status === "rejected") {
        clearInterval(payPollTimer);
        renderPayRequestBanner(data.latest_request);
      }
    }, 8000);
  }

  async function openPayModal(autoPromoCode = "") {
    const wantedPromo = typeof autoPromoCode === "string" ? autoPromoCode.trim() : "";
    if (!currentUser) {
      if (wantedPromo) {
        pendingAutoApplyPromoCode = wantedPromo;
      } else if (featuredPromo && featuredPromo.remaining > 0) {
        pendingAutoApplyPromoCode = featuredPromo.code;
      }
      openAuthModal(true);
      showToast("To'lov qilishdan oldin ism va telefoningiz bilan 3 soniyada ro'yxatdan o'ting!");
      return;
    }
    $("promoMsg").textContent = "";
    pendingReceiptDataUrl = "";
    $("inpReceiptFile").value = "";
    $("txtReceiptFile").textContent = "Chek rasmini (skrinshot) tanlang...";
    $("imgReceiptPreview").classList.add("hidden");
    $("uiCardNumber").textContent = appSettings.card_number || "9860 1201 1250 9787";
    $("uiCardHolder").textContent = appSettings.card_holder || "Zohidjon Tursunov";
    renderModalPayPricing(Number(appSettings.price_uzs || 24990));
    $("modalPay").classList.remove("hidden");

    const { data } = await api("/api/payments/checkout");
    if (data.ok) {
      featuredPromo = data.featured_promo || null;
      applyBrandingAndAuthUI();
      renderModalPayPricing(data.price_uzs);
      $("uiCardNumber").textContent = data.card_number || "9860 1201 1250 9787";
      $("uiCardHolder").textContent = data.card_holder || "Zohidjon Tursunov";
      renderPayRequestBanner(data.latest_request);

      const showAutoBox = Boolean(data.click_enabled || data.payme_enabled);
      $("autoMerchantsBox").classList.toggle("hidden", !showAutoBox);
      $("lnkPayClick").classList.toggle("hidden", !data.click_enabled);
      $("lnkPayPayme").classList.toggle("hidden", !data.payme_enabled);
      if (data.click_enabled) $("lnkPayClick").href = data.click_url;
      if (data.payme_enabled) $("lnkPayPayme").href = data.payme_url;

      if (wantedPromo && (!appliedPromo || appliedPromo.code.toUpperCase() !== wantedPromo.toUpperCase())) {
        $("inpPromoRedeem").value = wantedPromo;
        await redeemPromo();
      }
    }
  }

  function compressReceiptImage(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Rasmni o'qib bo'lmadi"));
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => resolve(reader.result);
        img.onload = () => {
          const maxDim = 1000;
          let w = img.width;
          let h = img.height;
          if (w > maxDim || h > maxDim) {
            if (w > h) {
              h = Math.round((h * maxDim) / w);
              w = maxDim;
            } else {
              w = Math.round((w * maxDim) / h);
              h = maxDim;
            }
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          resolve(canvas.toDataURL("image/jpeg", 0.78));
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  }

  async function submitReceiptToAdmin() {
    if (!pendingReceiptDataUrl) {
      showToast("📷 Iltimos, avval to'lov cheki rasmini (skrinshotini) tanlang!");
      return;
    }
    const btn = $("btnSubmitReceipt");
    btn.disabled = true;
    btn.textContent = "⏳ Yuborilmoqda...";

    const { data } = await api("/api/payments/receipt", {
      method: "POST",
      body: JSON.stringify({
        receipt_data_url: pendingReceiptDataUrl,
        sender_note: $("inpReceiptNote").value.trim(),
        promo_code: appliedPromo ? appliedPromo.code : "",
      }),
    });

    btn.disabled = false;
    btn.textContent = "✅ To'lov chekini yuborish";

    if (!data.ok) {
      showToast(data.error || data.message || "Xatolik yuz berdi");
      return;
    }

    showToast("✅ Chekingiz yuborildi! Admin tekshirishi bilan Premium avtomatik yonadi.");
    renderPayRequestBanner({ status: "pending" });
    await refreshConfigState();
  }

  async function redeemPromo() {
    const code = $("inpPromoRedeem").value.trim();
    const { data } = await api("/api/payments/promo", {
      method: "POST",
      body: JSON.stringify({ code }),
    });
    const msgEl = $("promoMsg");
    msgEl.textContent = data.message || data.error || "";
    msgEl.style.color = data.ok ? "var(--green)" : "var(--rose)";
    if (!data.ok) return;

    if (data.type === "discount") {
      appliedPromo = data;
      renderModalPayPricing(data.original_price_uzs);
      showToast(`🔥 ${data.discount_percent}% chegirma qo'llandi! Summa: ${fmtUzs(data.final_price_uzs)}`);
      return;
    }

    currentUser.is_paid = 1;
    applyBrandingAndAuthUI();
    setTimeout(() => {
      $("modalPay").classList.add("hidden");
      if (activeDeckData) openDeck(activeDeckData.deck.id);
    }, 900);
  }

  // ------------------------------------------------------------------
  // Admin Dashboard
  // ------------------------------------------------------------------
  async function openAdminDashboard() {
    switchMainView("admin");
    const { data } = await api("/api/admin/overview");
    if (!data.ok) {
      showToast(data.error || "Ruxsat yo'q");
      switchMainView("library");
      return;
    }

    pendingReceiptsCount = Number(data.stats.pending_receipts || 0);
    await refreshConfigState();

    $("admTotalUsers").textContent = data.stats.total_users;
    $("admPaidUsers").textContent = data.stats.paid_users;
    $("admRevenue").textContent = fmtUzs(data.stats.revenue_uzs);
    $("admTotalDecks").textContent = data.stats.total_decks;
    $("admPendingBadge").textContent = `${pendingReceiptsCount} ta kutilmoqda`;
    $("admAiKeys").textContent = data.ai_keys || 0;
    $("admAiDeck").innerHTML = publicDecks.concat(myDecks)
      .map(d => `<option value="${d.id}">${esc(d.title)} (${d.total_cards} savol)</option>`).join("");

    const s = data.settings || {};
    $("admCfgCardNum").value = s.card_number || "9860 1201 1250 9787";
    $("admCfgCardHolder").value = s.card_holder || "Zohidjon Tursunov";
    $("admCfgName").value = s.platform_name || "AntiUniTest";
    $("admCfgPrice").value = s.price_uzs || "24990";
    $("admCfgDemo").value = s.free_demo_limit || "15";
    $("admCfgTestMode").value = s.payment_test_mode || "false";
    $("admClickService").value = s.click_service_id || "";
    $("admClickMerchant").value = s.click_merchant_id || "";
    $("admClickSecret").value = s.click_secret_key || "";
    $("admPaymeMerchant").value = s.payme_merchant_id || "";
    $("admPaymeSecret").value = s.payme_secret_key || "";
    $("admSupportTg").value = s.support_telegram || "";

    // Render Incoming Receipts Table
    const reqs = data.payment_requests || [];
    $("admReceiptsTable").innerHTML = reqs.map(r => {
      const dt = new Date((r.created_at || 0) * 1000).toLocaleString("uz-UZ");
      const statusBadge = r.status === "pending"
        ? '<span class="badge badge-amber">⏳ Kutilmoqda</span>'
        : r.status === "approved"
        ? '<span class="badge badge-green">✓ Tasdiqlangan</span>'
        : '<span class="badge badge-rose">✕ Rad etilgan</span>';
      const promoBadge = r.promo_code
        ? `<br><span class="badge badge-amber" style="margin-top:3px">🎟 ${esc(r.promo_code)}</span>`
        : "";

      return `
        <tr style="${r.status === "pending" ? "background:var(--amber-soft)" : ""}">
          <td><b>#${r.id}</b><br><span style="font-size:11px; color:var(--muted)">${esc(dt)}</span></td>
          <td><b>${esc(r.full_name)}</b><br><span style="font-size:11.5px; color:var(--muted)">${esc(r.phone)}</span></td>
          <td><b>${fmtUzs(r.amount_uzs)}</b>${promoBadge}${r.sender_note ? `<br><span style="font-size:11.5px; color:var(--muted)">${esc(r.sender_note)}</span>` : ""}</td>
          <td>
            <button class="btn btn-outline" style="padding:4px 10px" data-zoom-req="${r.id}">🖼 Chekni ko'rish</button>
          </td>
          <td>${statusBadge}</td>
          <td>
            ${r.status === "pending" ? `
              <div style="display:flex; gap:6px; flex-wrap:wrap">
                <button class="btn btn-green" style="padding:5px 10px" data-rev-id="${r.id}" data-rev-act="approve">✓ Tasdiqlash</button>
                <button class="btn btn-danger" style="padding:5px 10px" data-rev-id="${r.id}" data-rev-act="reject">✕ Rad etish</button>
              </div>
            ` : "—"}
          </td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="6" style="color:var(--muted); text-align:center; padding:18px">Hozircha kelgan cheklar yo'q</td></tr>`;

    $("admReceiptsTable").querySelectorAll("[data-zoom-req]").forEach(btn => {
      btn.addEventListener("click", () => {
        const rid = Number(btn.getAttribute("data-zoom-req"));
        const found = reqs.find(x => x.id === rid);
        if (!found) return;
        $("zoomReceiptTitle").textContent = `#${found.id} — ${found.full_name} (${found.phone})`;
        $("zoomReceiptImg").src = found.receipt_data_url;
        $("modalReceiptZoom").classList.remove("hidden");
      });
    });

    $("admReceiptsTable").querySelectorAll("[data-rev-id]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const rid = Number(btn.getAttribute("data-rev-id"));
        const act = btn.getAttribute("data-rev-act");
        let note = "";
        if (act === "reject") {
          note = prompt("Rad etish sababi (ixtiyoriy):", "To'lov cheki tasdiqlanmadi") || "";
        }
        const { data: revRes } = await api("/api/admin/receipts/review", {
          method: "POST",
          body: JSON.stringify({ request_id: rid, action: act, admin_note: note }),
        });
        showToast(revRes.message || "Bajarildi!");
        openAdminDashboard();
      });
    });

    const basePriceNum = Number(s.price_uzs || 24990);
    $("admPromosTable").innerHTML = (data.promos || []).map(p => {
      const pct = Number(p.discount_percent || 100);
      const discPrice = Math.round(basePriceNum * (100 - pct) / 100);
      const rem = Math.max(0, Number(p.max_uses) - Number(p.used_count));
      const pctBadge = pct >= 100
        ? '<span class="badge badge-primary">100% (Bepul VIP)</span>'
        : `<span class="badge badge-amber">-${pct}% (${fmtUzs(discPrice)})</span>`;
      const featBtn = p.is_featured
        ? `<button class="btn btn-amber" style="padding:4px 9px; font-size:11.5px" data-feat-promo="${p.id}" data-feat-val="0">🔥 Bannerda faol</button>`
        : `<button class="btn btn-outline" style="padding:4px 9px; font-size:11.5px" data-feat-promo="${p.id}" data-feat-val="1">Bannerga qo'yish</button>`;

      return `
        <tr>
          <td><b><code>${esc(p.code)}</code></b></td>
          <td>${pctBadge}</td>
          <td><b>${p.used_count} / ${p.max_uses}</b> <span style="font-size:11.5px; color:var(--muted)">(Qoldi: ${rem})</span></td>
          <td>${featBtn}</td>
          <td>${p.used_count < p.max_uses ? '<span class="badge badge-green">Faol</span>' : '<span class="badge badge-muted">Tugagan</span>'}</td>
          <td><button class="btn btn-danger" style="padding:4px 9px" data-del-promo="${p.id}">O'chirish</button></td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="6" style="color:var(--muted)">Promo-kodlar yo'q</td></tr>`;

    $("admPromosTable").querySelectorAll("[data-feat-promo]").forEach(btn => {
      btn.addEventListener("click", async () => {
        await api("/api/admin/promos/toggle-featured", {
          method: "POST",
          body: JSON.stringify({
            id: Number(btn.getAttribute("data-feat-promo")),
            is_featured: Number(btn.getAttribute("data-feat-val")) === 1,
          }),
        });
        showToast("🔥 Aksiya banneri yangilandi!");
        openAdminDashboard();
      });
    });

    $("admPromosTable").querySelectorAll("[data-del-promo]").forEach(btn => {
      btn.addEventListener("click", async () => {
        await api("/api/admin/promos/delete", {
          method: "POST",
          body: JSON.stringify({ id: Number(btn.getAttribute("data-del-promo")) }),
        });
        openAdminDashboard();
      });
    });

    $("admUsersTable").innerHTML = (data.users || []).map(u => `
      <tr>
        <td>#${u.id}</td>
        <td><b>${esc(u.full_name)}</b> ${u.is_admin ? '<span class="badge badge-primary">Admin</span>' : ""}</td>
        <td>${esc(u.phone)}</td>
        <td><span class="badge badge-green">${u.mastered_count || 0} ta</span></td>
        <td>${u.deck_count || 0}</td>
        <td>${u.is_paid ? '<span class="badge badge-green">💎 Premium</span>' : '<span class="badge badge-muted">Demo</span>'}</td>
        <td>
          ${!u.is_admin ? `<button class="btn btn-outline" style="padding:4px 10px" data-tog-uid="${u.id}" data-tog-val="${u.is_paid ? 0 : 1}">
            ${u.is_paid ? "Premiumni o'chirish" : "✓ Premium yoqish"}
          </button>` : "—"}
        </td>
      </tr>
    `).join("");

    $("admUsersTable").querySelectorAll("[data-tog-uid]").forEach(btn => {
      btn.addEventListener("click", async () => {
        await api("/api/admin/users/toggle-paid", {
          method: "POST",
          body: JSON.stringify({
            user_id: Number(btn.getAttribute("data-tog-uid")),
            is_paid: Number(btn.getAttribute("data-tog-val")) === 1,
          }),
        });
        showToast("Foydalanuvchi holati yangilandi!");
        openAdminDashboard();
      });
    });

    $("admTxTable").innerHTML = (data.transactions || []).map(tx => `
      <tr>
        <td>#${tx.id}</td>
        <td><span class="badge badge-primary">${esc(tx.provider)}</span></td>
        <td>${esc(tx.full_name || "")} (${esc(tx.phone || tx.user_id)})</td>
        <td><b>${fmtUzs((tx.amount_tiyin || 0) / 100)}</b></td>
        <td>${tx.state === 2 ? '<span class="badge badge-green">To\'langan</span>' : tx.state === 1 ? '<span class="badge badge-amber">Kutilmoqda</span>' : '<span class="badge badge-rose">Bekor</span>'}</td>
      </tr>
    `).join("") || `<tr><td colspan="5" style="color:var(--muted)">Hozircha tranzaksiyalar yo'q</td></tr>`;
  }

  // ------------------------------------------------------------------
  // Event Listeners
  // ------------------------------------------------------------------
  $("navHomeBrand").addEventListener("click", () => { switchMainView("library"); loadHomeLeaderboard(); });
  $("btnNavLibrary").addEventListener("click", () => { switchMainView("library"); loadLibraryDecks(); loadHomeLeaderboard(); });
  $("btnNavLeaderboard").addEventListener("click", () => openFullLeaderboard(""));
  $("btnSeeFullLeaderboard").addEventListener("click", () => openFullLeaderboard(""));
  $("btnDeckLeaderboard").addEventListener("click", () => {
    if (activeDeckData) openFullLeaderboard(activeDeckData.deck.id);
  });
  $("selLbDeckFilter").addEventListener("change", refreshFullLeaderboard);
  $("btnRefreshLb").addEventListener("click", refreshFullLeaderboard);

  $("btnNavUpload").addEventListener("click", openUploadModal);
  $("btnHeroUpload").addEventListener("click", openUploadModal);
  $("btnUploadSmall").addEventListener("click", openUploadModal);

  $("btnNavUpgrade").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnHeroBuy").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnHeroApplyPromo").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnDemoUnlock").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnUnlockFromCard").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));

  $("btnNavAdmin").addEventListener("click", openAdminDashboard);
  $("btnAdminClose").addEventListener("click", () => switchMainView("library"));

  $("btnNavAuth").addEventListener("click", async () => {
    if (currentUser) {
      if (!confirm("Hisobdan chiqmoqchimisiz?")) return;
      await api("/api/auth/logout", { method: "POST" });
      authToken = "";
      currentUser = null;
      appliedPromo = null;
      localStorage.removeItem(TOKEN_KEY);
      applyBrandingAndAuthUI();
      switchMainView("library");
      loadLibraryDecks();
      loadHomeLeaderboard();
    } else {
      openAuthModal(false);
    }
  });

  // Auth modal bindings
  $("btnCloseAuth").addEventListener("click", () => $("modalAuth").classList.add("hidden"));
  $("tabAuthLogin").addEventListener("click", () => { isRegisterMode = false; syncAuthTabs(); });
  $("tabAuthReg").addEventListener("click", () => { isRegisterMode = true; syncAuthTabs(); });
  $("btnSubmitAuth").addEventListener("click", submitAuth);

  // Upload wizard bindings
  $("btnCloseUpload").addEventListener("click", () => $("modalUpload").classList.add("hidden"));
  $("dropZone").addEventListener("click", () => $("inpBazaFile").click());
  $("inpBazaFile").addEventListener("change", e => handleFileChosen(e.target.files[0]));
  $("dropZone").addEventListener("dragover", e => { e.preventDefault(); $("dropZone").classList.add("dragover"); });
  $("dropZone").addEventListener("dragleave", () => $("dropZone").classList.remove("dragover"));
  $("dropZone").addEventListener("drop", e => {
    e.preventDefault();
    $("dropZone").classList.remove("dragover");
    if (e.dataTransfer.files[0]) handleFileChosen(e.dataTransfer.files[0]);
  });
  $("btnAnalyzeBaza").addEventListener("click", analyzeUploadedBaza);
  $("btnBackStep1").addEventListener("click", () => {
    $("upStep2").classList.add("hidden");
    $("upStep1").classList.remove("hidden");
  });
  $("btnSaveDeckFinal").addEventListener("click", saveAnalyzedBaza);

  // Pay modal & Receipt bindings
  $("btnClosePay").addEventListener("click", () => $("modalPay").classList.add("hidden"));
  $("btnCloseZoom").addEventListener("click", () => $("modalReceiptZoom").classList.add("hidden"));
  $("btnCopyCard").addEventListener("click", () => {
    const rawDigits = ($("uiCardNumber").textContent || "").replace(/\s+/g, "");
    navigator.clipboard.writeText(rawDigits).then(() => {
      showToast(`📋 Karta raqami nusxalandi: ${rawDigits}`);
    });
  });
  $("inpReceiptFile").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    $("txtReceiptFile").textContent = `⏳ Tayyorlanmoqda: ${f.name}...`;
    try {
      pendingReceiptDataUrl = await compressReceiptImage(f);
      $("txtReceiptFile").textContent = `✓ Tanlandi: ${f.name}`;
      $("imgReceiptPreview").src = pendingReceiptDataUrl;
      $("imgReceiptPreview").classList.remove("hidden");
    } catch (err) {
      showToast("Rasmni o'qishda xatolik");
    }
  });
  $("btnSubmitReceipt").addEventListener("click", submitReceiptToAdmin);
  $("btnRedeemPromo").addEventListener("click", redeemPromo);
  $("btnModalQuickApplyPromo").addEventListener("click", async () => {
    if (!featuredPromo) return;
    $("inpPromoRedeem").value = featuredPromo.code;
    await redeemPromo();
  });

  // Study controls
  $("btnBackToLib").addEventListener("click", () => {
    switchMainView("library");
    loadLibraryDecks();
    loadHomeLeaderboard();
  });

  $("btnShareDeck").addEventListener("click", () => {
    if (!activeDeckData) return;
    const shareUrl = `${window.location.origin}/?share=${activeDeckData.deck.share_code}`;
    navigator.clipboard.writeText(shareUrl).then(() => {
      showToast("🔗 Baza ulashish ssilkasi nusxalandi! Guruhga yuborishingiz mumkin.");
    });
  });

  $("btnResetDeckProgress").addEventListener("click", async () => {
    if (!activeDeckData || !confirm("Ushbu bazadagi barcha yodlangan natijalaringizni nolga tushirmoqchimisiz?")) return;
    if (currentUser) {
      await api("/api/srs/reset", { method: "POST", body: JSON.stringify({ deck_id: activeDeckData.deck.id }) });
    } else {
      localStorage.removeItem(GUEST_SRS_KEY);
    }
    openDeck(activeDeckData.deck.id);
  });

  document.querySelectorAll("[data-smode]").forEach(btn => {
    btn.addEventListener("click", () => setStudyMode(btn.getAttribute("data-smode")));
  });
  $("selStudyQueue").addEventListener("change", rebuildStudyQueue);
  $("chkHintCount").addEventListener("change", renderStudySubView);

  document.querySelectorAll("[data-qjump]").forEach(box => {
    box.addEventListener("click", () => {
      $("selStudyQueue").value = box.getAttribute("data-qjump");
      rebuildStudyQueue();
    });
  });

  $("btnAnkiReveal").addEventListener("click", revealAnkiCard);
  $("btnAnkiToggleWrong").addEventListener("click", () => {
    ankiShowWrong = !ankiShowWrong;
    $("ankiWrongBox").classList.toggle("hidden", !ankiShowWrong);
  });
  document.querySelectorAll("[data-agrade]").forEach(btn => {
    btn.addEventListener("click", () => gradeAnkiCard(Number(btn.getAttribute("data-agrade"))));
  });
  $("btnAnkiPrev").addEventListener("click", () => {
    if (!studyQueue.length) return;
    qIdx = (qIdx - 1 + studyQueue.length) % studyQueue.length;
    renderAnkiCard();
  });
  $("btnAnkiNext").addEventListener("click", () => {
    if (!studyQueue.length) return;
    qIdx = (qIdx + 1) % studyQueue.length;
    renderAnkiCard();
  });
  $("btnAnkiResetQueue").addEventListener("click", () => {
    $("selStudyQueue").value = "srs";
    rebuildStudyQueue();
  });

  function toggleStarActiveCard() {
    const c = currentStudyCard();
    if (!c) return;
    c.srs.star = !c.srs.star;
    saveCardSrs(c);
    updateStudyStatsUI();
    renderStudySubView();
  }
  $("btnAnkiStar").addEventListener("click", toggleStarActiveCard);
  $("btnQuizStar").addEventListener("click", toggleStarActiveCard);

  $("btnQuizCheck").addEventListener("click", checkPracticeQuiz);
  $("btnQuizNext").addEventListener("click", () => {
    qIdx++;
    if (qIdx >= studyQueue.length) rebuildStudyQueue();
    else renderPracticeQuiz();
  });

  document.querySelectorAll(".exam-start-btn").forEach(btn => {
    btn.addEventListener("click", () => startTimedExam(Number(btn.getAttribute("data-ecount"))));
  });
  $("btnExamPrev").addEventListener("click", () => {
    if (examPos > 0) { examPos--; drawExamQuestion(); }
  });
  $("btnExamNext").addEventListener("click", () => {
    if (examPos < examQuestions.length - 1) { examPos++; drawExamQuestion(); }
  });
  $("btnExamFinish").addEventListener("click", finishTimedExam);

  $("inpStudySearch").addEventListener("input", renderStudyBrowse);
  $("chkStudyShowWrong").addEventListener("change", renderStudyBrowse);

  // Admin bindings
  $("btnSaveAdminSettings").addEventListener("click", async () => {
    const payload = {
      card_number: $("admCfgCardNum").value,
      card_holder: $("admCfgCardHolder").value,
      platform_name: $("admCfgName").value,
      price_uzs: $("admCfgPrice").value,
      free_demo_limit: $("admCfgDemo").value,
      payment_test_mode: $("admCfgTestMode").value,
      click_service_id: $("admClickService").value,
      click_merchant_id: $("admClickMerchant").value,
      click_secret_key: $("admClickSecret").value,
      payme_merchant_id: $("admPaymeMerchant").value,
      payme_secret_key: $("admPaymeSecret").value,
      support_telegram: $("admSupportTg").value,
    };
    const { data } = await api("/api/admin/settings", { method: "POST", body: JSON.stringify(payload) });
    if (data.ok) {
      appSettings = data.settings;
      await refreshConfigState();
      showToast("💾 Sozlamalar saqlandi!");
    }
  });

  $("btnCreatePromo").addEventListener("click", async () => {
    const code = $("admPromoCode").value.trim();
    const max_uses = Number($("admPromoUses").value || 15);
    const discount_percent = Number($("admPromoPct").value || 50);
    const is_featured = $("admPromoFeatured").checked;
    const { data } = await api("/api/admin/promos/create", {
      method: "POST",
      body: JSON.stringify({ code, max_uses, discount_percent, is_featured }),
    });
    if (data.ok) {
      $("admPromoCode").value = "";
      showToast("🎟 Promo-kod yaratildi!");
      openAdminDashboard();
    } else {
      showToast(data.error || "Xatolik");
    }
  });

  $("btnAiBatch").addEventListener("click", async () => {
    const did = Number($("admAiDeck").value || 0);
    if (!did) return;
    const btn = $("btnAiBatch");
    const prog = $("admAiProgress");
    btn.disabled = true;
    let strikes = 0;
    while (true) {
      const { data } = await api("/api/admin/explain/batch", { method: "POST", body: JSON.stringify({ deck_id: did }) });
      if (!data.ok) {
        prog.textContent = "❌ " + (data.error || "Xatolik");
        break;
      }
      prog.textContent = `⏳ ${data.total - data.remaining} / ${data.total} tayyor` + (data.failed ? ` (xato: ${data.failed})` : "");
      if (data.remaining === 0) {
        prog.textContent = `✅ Hammasi tayyor: ${data.total} / ${data.total}`;
        break;
      }
      if (data.done === 0) {
        strikes++;
        if (strikes >= 3) {
          prog.textContent = `⚠️ To'xtadi (${data.total - data.remaining}/${data.total}). ${data.error || "Key'lar limitga yetdi"}. Birozdan keyin qayta bosing.`;
          break;
        }
        await new Promise(r => setTimeout(r, 4000));
      } else {
        strikes = 0;
      }
    }
    btn.disabled = false;
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", e => {
    if ($("viewStudy").classList.contains("hidden")) return;
    if (e.target && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
    if (!$("modalUpload").classList.contains("hidden") || !$("modalAuth").classList.contains("hidden") || !$("modalPay").classList.contains("hidden")) return;

    if (studyMode === "anki") {
      if (e.code === "Space" || e.code === "Enter") {
        e.preventDefault();
        if (!ankiRevealed) revealAnkiCard();
      } else if (ankiRevealed && ["1", "2", "3", "4"].includes(e.key)) {
        e.preventDefault();
        gradeAnkiCard(Number(e.key) - 1);
      } else if (e.key.toLowerCase() === "s") {
        e.preventDefault();
        toggleStarActiveCard();
      }
    } else if (studyMode === "quiz") {
      if (e.code === "Enter") {
        e.preventDefault();
        if (!quizChecked) checkPracticeQuiz();
        else $("btnQuizNext").click();
      } else if (!quizChecked && e.key >= "1" && e.key <= "9") {
        const idx = Number(e.key) - 1;
        const optBtn = document.querySelector(`[data-qopt="${idx}"]`);
        if (optBtn) optBtn.click();
      }
    }
  });

  bootApp();
})();
