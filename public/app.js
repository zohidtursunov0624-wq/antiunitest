(() => {
  const TOKEN_KEY = "antiunitest_token";
  const THEME_KEY = "antiunitest_theme";
  const GUEST_SRS_KEY = "antiunitest_guest_srs";

  let authToken = localStorage.getItem(TOKEN_KEY) || "";
  let currentUser = null;
  let appSettings = { platform_name: "AntiUniTest", price_uzs: "24990", free_demo_limit: "15" };
  let aiVisionEnabled = false;

  let publicDecks = [];
  let myDecks = [];

  // Library Filter, Course Folders & Organize/Merge State
  let libSearchQuery = "";
  let activeCourseFilter = "__ALL__"; // "__ALL__" | "__UNGROUPED__" | "<group_name>"
  let deckSelectMode = false;
  let selectedDeckIds = new Set();
  const collapsedCourseFolders = new Set();
  let editingDeckData = null; // { deck, topics } for #modalDeckEdit
  let appendTargetDeckId = 0; // >0 when #modalUpload appends into existing deck
  let organizeSelectedIds = new Set();
  let organizeActiveMode = "group"; // group | merge
  let mergeTitleEditedManually = false;

  // Active Study State
  let activeDeckData = null; // { deck, topics, cards, has_full_access, demo_limit, locked_count }
  let selectedTopicId = 0;   // 0 = all topics
  let studyMode = "anki";    // anki | quiz | exam | browse
  let studyQueue = [];
  let qIdx = 0;
  let sessionRight = 0;
  let sessionTotal = 0;

  // Anki card state
  let ankiRevealed = false;
  let ankiShowWrong = false;
  let ankiPeekOcclusion = false;

  // Practice Quiz state
  let quizShuffled = [];
  let quizPicked = new Set();
  let quizChecked = false;

  // Timed Exam state
  let examQuestions = []; // [{ card, opts, picked: Set }]
  let examPos = 0;
  let examTimerSec = 0;
  let examInterval = null;

  // Upload & Photo Studio Wizard state
  let uploadSourceTab = "doc"; // doc | photo
  let pendingUploadFile = null; // { name, file }
  let pendingScannedPdf = null; // { pdfDoc, numPages, name }
  let photoDrafts = []; // [{ id, dataUrl, mediaUrl, q, cText, wText, x, aiDone }]
  let previewTopicsPayload = [];
  let previewFormatName = "auto";

  // Card Add / Edit Modal state
  let editingCardRef = null; // null = add new card to activeDeckData, object = edit existing card
  let cardEditImageUrl = "";
  let cardEditPendingDataUrl = "";
  let cardEditAiExplain = null;

  // Image Occlusion Editor state
  let occlTargetCard = null;
  let occlDraftBoxes = [];

  // Auth modal mode
  let isRegisterMode = false;

  // Payment & Promo state
  let pendingReceiptsCount = 0;
  let pendingReceiptDataUrl = "";
  let payPollTimer = null;
  let featuredPromo = null;
  let appliedPromo = null;
  let pendingAutoApplyPromoCode = "";

  // Zoom Lightbox state
  let isLightboxZoomed = false;

  // ------------------------------------------------------------------
  // Utilities & iOS Helpers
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

  const INLINE_MEDIA_RE = /\[img:(\/api\/media\/\d+)\]/g;

  function cardHasAnyImage(c) {
    if (!c) return false;
    if (c.img || c.has_img) return true;
    const allOpts = (c.c || []).concat(c.w || []);
    return allOpts.some(t => typeof t === "string" && t.includes("[img:/api/media/"));
  }

  function renderRichOptionHTML(raw) {
    const str = String(raw ?? "");
    if (!str.includes("[img:/api/media/")) {
      return `<span>${esc(str)}</span>`;
    }
    const imgs = [];
    const textOnly = str.replace(INLINE_MEDIA_RE, (_, url) => {
      imgs.push(url);
      return "";
    }).trim();

    const imgsHtml = imgs.map(u =>
      `<img src="${esc(u)}" class="opt-inline-img" alt="Variant rasmi" loading="lazy" />`
    ).join("");

    return `<div style="display:flex; flex-direction:column; gap:4px">${imgsHtml}${textOnly ? `<span>${esc(textOnly)}</span>` : ""}</div>`;
  }

  function stripImgTokens(s) {
    return String(s ?? "").replace(INLINE_MEDIA_RE, "").trim();
  }

  function fmtUzs(n) {
    const num = Number(n || 0);
    return num.toLocaleString("en-US") + " so'm";
  }

  function nowSec() {
    return Math.floor(Date.now() / 1000);
  }

  function isSrsDue(srs) {
    const d = Number(srs?.due || 0);
    if (d <= 0) return true;
    // Legacy small step counter (< 1e8) vs Unix timestamp
    if (d < 100_000_000) return true;
    return d <= nowSec();
  }

  function haptic(type = "light") {
    try {
      const tg = window.Telegram && window.Telegram.WebApp;
      if (tg && tg.HapticFeedback) {
        if (type === "success" || type === "error" || type === "warning") {
          tg.HapticFeedback.notificationOccurred(type);
        } else {
          tg.HapticFeedback.impactOccurred(type);
        }
      }
    } catch (e) {}
  }

  function showToast(msg) {
    const t = $("toast");
    if (!t) return;
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(showToast._tm);
    showToast._tm = setTimeout(() => t.classList.add("hidden"), 3400);
  }

  // iOS Safari & Telegram WKWebView safe clipboard copy + Share Sheet
  async function copyTextSafe(text, successMsg = "Nusxalandi!") {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        haptic("light");
        showToast(successMsg);
        return true;
      }
    } catch (e) {}

    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-9999px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, text.length);
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      if (ok) {
        haptic("light");
        showToast(successMsg);
        return true;
      }
    } catch (e) {}

    await uiPrompt("Nusxalash uchun matn:", text, "Yopish");
    return false;
  }

  async function shareOrCopyUrl(title, url) {
    if (navigator.share) {
      try {
        await navigator.share({ title, url });
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }
    await copyTextSafe(url, "🔗 Baza ulashish ssilkasi nusxalandi!");
  }

  // iOS WKWebView safe Replacement for window.confirm & window.prompt
  function openCustomDialog({ title, message, defaultValue = null, okText = "Tasdiqlash" }) {
    return new Promise(resolve => {
      const modal = $("modalDialog");
      const inp = $("dlgInput");
      $("dlgTitle").textContent = title || "Tasdiqlash";
      $("dlgMessage").textContent = message || "";
      $("btnDlgOk").textContent = okText;

      const isPrompt = defaultValue !== null;
      inp.classList.toggle("hidden", !isPrompt);
      if (isPrompt) {
        inp.value = defaultValue;
      }

      modal.classList.remove("hidden");
      if (isPrompt) {
        setTimeout(() => inp.focus(), 40);
      }

      function cleanup(val) {
        modal.classList.add("hidden");
        $("btnDlgOk").removeEventListener("click", onOk);
        $("btnDlgCancel").removeEventListener("click", onCancel);
        inp.removeEventListener("keydown", onKey);
        resolve(val);
      }
      function onOk() {
        cleanup(isPrompt ? inp.value : true);
      }
      function onCancel() {
        cleanup(isPrompt ? null : false);
      }
      function onKey(e) {
        if (e.key === "Enter") {
          e.preventDefault();
          onOk();
        }
      }

      $("btnDlgOk").addEventListener("click", onOk);
      $("btnDlgCancel").addEventListener("click", onCancel);
      inp.addEventListener("keydown", onKey);
    });
  }

  function uiConfirm(message, title = "Tasdiqlash") {
    return openCustomDialog({ title, message, defaultValue: null });
  }

  function uiPrompt(message, defaultValue = "", okText = "Saqlash") {
    return openCustomDialog({ title: message, message: "", defaultValue, okText });
  }

  // iOS-safe memory-efficient image resizer & compressor (handles 12MP–48MP iPhone photos & avoids 16.7MP canvas crash)
  function compressImageFile(file, maxDim = 1200, quality = 0.82) {
    return new Promise((resolve, reject) => {
      if (!file) {
        reject(new Error("Fayl tanlanmadi"));
        return;
      }

      const fallbackReadAsDataURL = () => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error("Rasmni o'qib bo'lmadi"));
        reader.onload = () => resolve(reader.result);
        reader.readAsDataURL(file);
      };

      const drawToJpeg = (source, srcW, srcH, cleanupFn) => {
        try {
          let w = srcW || 800;
          let h = srcH || 600;
          if (w > maxDim || h > maxDim) {
            if (w >= h) {
              h = Math.max(1, Math.round((h * maxDim) / w));
              w = maxDim;
            } else {
              w = Math.max(1, Math.round((w * maxDim) / h));
              h = maxDim;
            }
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, 0, w, h);
          ctx.drawImage(source, 0, 0, w, h);
          const out = canvas.toDataURL("image/jpeg", quality);
          if (cleanupFn) cleanupFn();
          resolve(out);
        } catch (err) {
          if (cleanupFn) cleanupFn();
          fallbackReadAsDataURL();
        }
      };

      if (window.URL && URL.createObjectURL) {
        const objUrl = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => drawToJpeg(img, img.naturalWidth || img.width, img.naturalHeight || img.height, () => URL.revokeObjectURL(objUrl));
        img.onerror = () => {
          URL.revokeObjectURL(objUrl);
          fallbackReadAsDataURL();
        };
        img.src = objUrl;
      } else {
        fallbackReadAsDataURL();
      }
    });
  }

  function openImageZoom(src, title = "Rasmni kattalashtirish") {
    if (!src) return;
    isLightboxZoomed = false;
    const img = $("zoomReceiptImg");
    $("zoomReceiptTitle").textContent = title;
    img.src = src;
    img.style.maxWidth = "100%";
    img.style.width = "auto";
    $("btnZoomToggleScale").textContent = "🔍 2x";
    $("modalReceiptZoom").classList.remove("hidden");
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
    let res;
    try {
      res = await fetch(path, Object.assign({}, opts, { headers }));
    } catch (netErr) {
      return { status: 0, data: { ok: false, error: "Internet aloqasi uzildi. Qayta urinib ko'ring." } };
    }
    const rawText = await res.text();
    try {
      const data = JSON.parse(rawText);
      if (res.status === 403 && data && data.code === "PRO_REQUIRED") {
        if ($("modalPay") && $("modalPay").classList.contains("hidden")) {
          openPayModal(featuredPromo ? featuredPromo.code : "");
        }
        if (data.error) showToast(data.error);
      }
      return { status: res.status, data };
    } catch (e) {
      if (res.status === 413) {
        return { status: 413, data: { ok: false, error: "Fayl hajmi server limitidan (4.5 MB) oshdi (HTTP 413)." } };
      }
      if (res.status === 504) {
        return { status: 504, data: { ok: false, error: "Server javob vaqti tugadi (HTTP 504 Timeout)." } };
      }
      return { status: res.status, data: { ok: false, error: `Server xatosi (HTTP ${res.status})` } };
    }
  }

  // ------------------------------------------------------------------
  // Pure-JS Browser .docx ZIP Unpacker + Gzip + Byte Hash Deduplicator
  // (Eliminates Vercel 4.5 MB payload limit for 20–100 MB image .docx files!)
  // ------------------------------------------------------------------
  function uint8ToBase64(u8) {
    const CHUNK = 0x8000;
    const parts = [];
    for (let i = 0; i < u8.length; i += CHUNK) {
      parts.push(String.fromCharCode.apply(null, u8.subarray(i, i + CHUNK)));
    }
    return btoa(parts.join(""));
  }

  async function hashBytesHex(u8) {
    if (window.crypto && crypto.subtle && crypto.subtle.digest) {
      try {
        const digest = await crypto.subtle.digest("SHA-256", u8);
        return Array.from(new Uint8Array(digest)).map(b => b.toString(16).padStart(2, "0")).join("");
      } catch (e) {}
    }
    let h1 = 0x811c9dc5;
    for (let i = 0; i < u8.length; i++) {
      h1 ^= u8[i];
      h1 = Math.imul(h1, 0x01000193) >>> 0;
    }
    return `${u8.length}_${h1.toString(16)}`;
  }

  async function gzipStringToBase64(str) {
    if (typeof CompressionStream === "undefined") return null;
    try {
      const enc = new TextEncoder().encode(str);
      const cs = new Blob([enc]).stream().pipeThrough(new CompressionStream("gzip"));
      const gzBuf = await new Response(cs).arrayBuffer();
      return uint8ToBase64(new Uint8Array(gzBuf));
    } catch (e) {
      return null;
    }
  }

  async function unpackDocxZipEntries(file) {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const dv = new DataView(buf);

    if (bytes.length < 22) {
      throw new Error("Fayl bo'sh yoki noto'g'ri.");
    }
    // Check legacy binary .doc OLE2 Compound Document signature (D0 CF 11 E0)
    if (dv.getUint32(0, true) === 0xe011cfd0) {
      throw new Error("Bu fayl eski Word (.doc) formatida! Word dasturida 'Сохранить как -> Документ Word (.docx)' qilib saqlab yuklang.");
    }
    if (dv.getUint32(0, true) !== 0x04034b50) {
      throw new Error("Word (.docx) fayli shikastlangan yoki ZIP emas.");
    }

    let eocdPos = -1;
    const minSearch = Math.max(0, bytes.length - 65558);
    for (let i = bytes.length - 22; i >= minSearch; i--) {
      if (dv.getUint32(i, true) === 0x06054b50) {
        eocdPos = i;
        break;
      }
    }
    if (eocdPos === -1) {
      throw new Error("Word (.docx) ZIP tuzilmasi o'qilmadi.");
    }

    const cdCount = dv.getUint16(eocdPos + 10, true);
    const cdOffset = dv.getUint32(eocdPos + 16, true);
    const decoder = new TextDecoder("utf-8");
    const entries = new Map();

    let ptr = cdOffset;
    for (let idx = 0; idx < cdCount && ptr + 46 <= bytes.length; idx++) {
      if (dv.getUint32(ptr, true) !== 0x02014b50) break;
      const method = dv.getUint16(ptr + 10, true);
      const compSize = dv.getUint32(ptr + 20, true);
      const uncompSize = dv.getUint32(ptr + 24, true);
      const nameLen = dv.getUint16(ptr + 28, true);
      const extraLen = dv.getUint16(ptr + 30, true);
      const commentLen = dv.getUint16(ptr + 32, true);
      const localOffset = dv.getUint32(ptr + 42, true);
      const name = decoder.decode(bytes.subarray(ptr + 46, ptr + 46 + nameLen));
      entries.set(name, { name, method, compSize, uncompSize, localOffset });
      ptr += 46 + nameLen + extraLen + commentLen;
    }

    async function readEntryBytes(entryName) {
      const ent = entries.get(entryName);
      if (!ent) return null;
      const lh = ent.localOffset;
      if (lh + 30 > bytes.length || dv.getUint32(lh, true) !== 0x04034b50) return null;
      const lNameLen = dv.getUint16(lh + 26, true);
      const lExtraLen = dv.getUint16(lh + 28, true);
      const dataStart = lh + 30 + lNameLen + lExtraLen;
      const slice = bytes.subarray(dataStart, dataStart + ent.compSize);

      if (ent.method === 0) {
        return slice;
      }
      if (ent.method === 8) {
        if (typeof DecompressionStream === "undefined") {
          throw new Error("NO_DECOMPRESSION_STREAM");
        }
        const ds = new Blob([slice]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
        const ab = await new Response(ds).arrayBuffer();
        return new Uint8Array(ab);
      }
      throw new Error(`Noma'lum ZIP siqish turi (${ent.method})`);
    }

    return { entries, readEntryBytes };
  }

  function normalizeDocxRelPath(target) {
    let t = String(target || "").trim().replace(/\\/g, "/");
    if (!t) return "";
    if (t.startsWith("/")) return t.replace(/^\/+/, "");
    const parts = ("word/" + t).split("/");
    const stack = [];
    for (const seg of parts) {
      if (!seg || seg === ".") continue;
      if (seg === "..") stack.pop();
      else stack.push(seg);
    }
    return stack.join("/");
  }

  // ------------------------------------------------------------------
  // Theme & Telegram Mini App Init
  // ------------------------------------------------------------------
  function syncThemeIcon() {
    const isLight = document.documentElement.classList.contains("light");
    const btn = $("btnThemeToggle");
    if (btn) {
      btn.innerHTML = isLight
        ? `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`
        : `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`;
    }
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) metaTheme.setAttribute("content", isLight ? "#f3f6fc" : "#040711");
  }

  function initTheme() {
    if (localStorage.getItem(THEME_KEY) === "light") {
      document.documentElement.classList.add("light");
    }
    syncThemeIcon();
    $("btnThemeToggle").addEventListener("click", () => {
      document.documentElement.classList.toggle("light");
      const isLight = document.documentElement.classList.contains("light");
      localStorage.setItem(THEME_KEY, isLight ? "light" : "dark");
      syncThemeIcon();
    });
  }

  // Pointer-tracking spotlight halo + XP celebration confetti burst
  function initSpotlightTracking() {
    let rafId = 0;
    document.addEventListener("pointermove", e => {
      if (e.pointerType === "touch") return;
      const target = e.target && e.target.closest ? e.target.closest(".deck-card, .spotlight-surface") : null;
      if (!target || rafId) return;
      const cx = e.clientX;
      const cy = e.clientY;
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        const rect = target.getBoundingClientRect();
        target.style.setProperty("--mx", `${Math.round(cx - rect.left)}px`);
        target.style.setProperty("--my", `${Math.round(cy - rect.top)}px`);
      });
    }, { passive: true });
  }

  function spawnXpBurst(anchorEl, label = "+10 XP") {
    if (!anchorEl || !anchorEl.getBoundingClientRect) return;
    const rect = anchorEl.getBoundingClientRect();
    const ox = rect.left + rect.width / 2;
    const oy = rect.top + Math.min(24, rect.height / 2);

    const badge = document.createElement("div");
    badge.className = "xp-float-badge";
    badge.textContent = `⚡ ${label}`;
    badge.style.left = `${ox}px`;
    badge.style.top = `${oy}px`;
    document.body.appendChild(badge);
    setTimeout(() => badge.remove(), 880);

    const colors = ["#34d399", "#60a5fa", "#a78bfa", "#fbbf24", "#fb7185"];
    for (let i = 0; i < 14; i++) {
      const dot = document.createElement("div");
      dot.className = "confetti-dot";
      dot.style.background = colors[i % colors.length];
      dot.style.left = `${ox}px`;
      dot.style.top = `${oy}px`;
      document.body.appendChild(dot);
      const angle = (Math.PI * 2 * i) / 14 + (Math.random() - 0.5) * 0.35;
      const dist = 36 + Math.random() * 48;
      const dx = Math.cos(angle) * dist;
      const dy = Math.sin(angle) * dist - 14;
      const rot = Math.round((Math.random() - 0.5) * 260);
      requestAnimationFrame(() => {
        dot.style.transform = `translate3d(${dx.toFixed(1)}px, ${dy.toFixed(1)}px, 0) rotate(${rot}deg) scale(0.3)`;
        dot.style.opacity = "0";
      });
      setTimeout(() => dot.remove(), 760);
    }
  }

  // Interactive 3D Hero Live Flashcard Showcase
  const HERO_DEMOS = [
    {
      course: "📁 2-kurs",
      subject: "Anatomiya",
      mode: "🎭 Image Occlusion",
      q: "Yurakning chap bo'lmachasi va chap qorinchasi orasidagi #1 raqamli klapan qaysi?",
      maskedLabel: "? #1 Klapan",
      unmaskedLabel: "✓ Mitral (2 tabaqali)",
      answer: "Ikki tabaqali (Mitral) klapan",
      mnemonic: "🧠 Vizual assotsiatsiya: «Mitral shlyapa 2 shoxli — Chap yurakda joylashgan!» (O'ng tomonda esa 3 tabaqali Trikuspidal).",
      svg: `
        <svg width="240" height="118" viewBox="0 0 240 118" fill="none">
          <rect x="28" y="14" width="84" height="40" rx="12" fill="rgba(59,130,246,0.16)" stroke="#60a5fa" stroke-width="1.5"/>
          <text x="70" y="38" fill="#93c5fd" font-size="11" font-weight="700" text-anchor="middle">O'ng bo'lmacha</text>
          <rect x="128" y="14" width="84" height="40" rx="12" fill="rgba(244,63,94,0.18)" stroke="#fb7185" stroke-width="1.5"/>
          <text x="170" y="38" fill="#fda4af" font-size="11" font-weight="700" text-anchor="middle">Chap bo'lmacha</text>
          <rect x="28" y="66" width="84" height="40" rx="12" fill="rgba(59,130,246,0.1)" stroke="#3b82f6" stroke-width="1.5"/>
          <text x="70" y="90" fill="#93c5fd" font-size="11" font-weight="700" text-anchor="middle">O'ng qorincha</text>
          <rect x="128" y="66" width="84" height="40" rx="12" fill="rgba(244,63,94,0.12)" stroke="#f43f5e" stroke-width="1.5"/>
          <text x="170" y="90" fill="#fda4af" font-size="11" font-weight="700" text-anchor="middle">Chap qorincha</text>
          <line x1="70" y1="54" x2="70" y2="66" stroke="#38bdf8" stroke-width="3" stroke-linecap="round"/>
          <line x1="170" y1="54" x2="170" y2="66" stroke="#34d399" stroke-width="3" stroke-linecap="round"/>
        </svg>`,
      pillPos: "right: 22px; top: 46px;",
    },
    {
      course: "📁 2-kurs",
      subject: "Gistologiya",
      mode: "🖼 Rasmli Sxema",
      q: "Oshqozon fundal bezi sxemasida xlorid kislota (HCl) ishlab chiqaruvchi #3 hujayra qaysi?",
      maskedLabel: "? #3 Hujayra",
      unmaskedLabel: "✓ Parietal (3)",
      answer: "Parietal (oksin) hujayralar — #3",
      mnemonic: "👁 Sxemada 2 soniyada tanish: bez devori tashqarisiga bo'rtib turgan yirik pushti uchburchak hujayra = Parietal (devoroldi = HCl)!",
      svg: `
        <svg width="240" height="118" viewBox="0 0 240 118" fill="none">
          <path d="M95 12v82c0 9 7 15 16 15s16-6 16-15V12" stroke="#a78bfa" stroke-width="12" stroke-linecap="round" opacity="0.35"/>
          <path d="M95 12v82c0 9 7 15 16 15s16-6 16-15V12" stroke="#c4b5fd" stroke-width="2.2" stroke-linecap="round"/>
          <circle cx="83" cy="30" r="8" fill="rgba(56,189,248,0.35)" stroke="#38bdf8" stroke-width="1.5"/>
          <text x="64" y="34" fill="#7dd3fc" font-size="10" font-weight="700">#2</text>
          <circle cx="136" cy="58" r="13" fill="rgba(244,63,94,0.38)" stroke="#fb7185" stroke-width="2"/>
          <circle cx="84" cy="84" r="10" fill="rgba(139,92,246,0.38)" stroke="#a78bfa" stroke-width="1.5"/>
          <text x="63" y="88" fill="#c4b5fd" font-size="10" font-weight="700">#4</text>
        </svg>`,
      pillPos: "right: 26px; top: 45px;",
    },
    {
      course: "📁 2-kurs",
      subject: "Biokimyo",
      mode: "🤖 AI Mnemonika",
      q: "Mitoxondriya ichki membranasida H+ gradiyenti hisobiga ATF sintezlovchi kompleks qaysi?",
      maskedLabel: "? V-Kompleks",
      unmaskedLabel: "✓ F0F1 ATF-sintaza",
      answer: "V-kompleks (F0F1 ATF-sintaza)",
      mnemonic: "⚡ F0 — proton o'tkazuvchi kanal ('O' harfi teshik/kanalga o'xshaydi), F1 — matriksga qaragan katalitik boshcha!",
      svg: `
        <svg width="240" height="118" viewBox="0 0 240 118" fill="none">
          <line x1="18" y1="54" x2="222" y2="54" stroke="#34d399" stroke-width="2" stroke-dasharray="5 4" opacity="0.6"/>
          <line x1="18" y1="68" x2="222" y2="68" stroke="#34d399" stroke-width="2" stroke-dasharray="5 4" opacity="0.6"/>
          <rect x="44" y="42" width="28" height="36" rx="8" fill="rgba(59,130,246,0.3)" stroke="#60a5fa" stroke-width="1.5"/>
          <text x="58" y="64" fill="#bfdbfe" font-size="11" font-weight="800" text-anchor="middle">I</text>
          <rect x="86" y="44" width="28" height="34" rx="8" fill="rgba(139,92,246,0.3)" stroke="#a78bfa" stroke-width="1.5"/>
          <text x="100" y="64" fill="#ddd6fe" font-size="11" font-weight="800" text-anchor="middle">III</text>
          <rect x="152" y="40" width="32" height="34" rx="7" fill="rgba(16,185,129,0.32)" stroke="#34d399" stroke-width="1.8"/>
          <circle cx="168" cy="91" r="14" fill="rgba(245,158,11,0.28)" stroke="#fbbf24" stroke-width="1.8"/>
        </svg>`,
      pillPos: "right: 22px; top: 44px;",
    },
  ];
  let heroDemoIdx = 0;
  let heroDemoRevealed = false;

  function renderHeroInteractiveDemo() {
    const cardEl = $("heroDemoCard");
    if (!cardEl) return;
    const item = HERO_DEMOS[heroDemoIdx % HERO_DEMOS.length];
    $("heroDemoCourseBadge").textContent = item.course;
    $("heroDemoSubjectBadge").textContent = item.subject;
    $("heroDemoStateBadge").textContent = item.mode;
    $("heroDemoQ").textContent = item.q;
    $("heroDemoDiagram").innerHTML =
      item.svg +
      `<span class="demo-occl-pill ${heroDemoRevealed ? "unmasked" : "masked"}" style="${item.pillPos}">${esc(heroDemoRevealed ? item.unmaskedLabel : item.maskedLabel)}</span>`;

    $("heroDemoPrompt").classList.toggle("hidden", heroDemoRevealed);
    const ansBox = $("heroDemoAnswer");
    ansBox.classList.toggle("hidden", !heroDemoRevealed);
    if (heroDemoRevealed) {
      ansBox.innerHTML = `
        <div style="font-weight:800; color:#34d399; margin-bottom:4px">✓ ${esc(item.answer)}</div>
        <div style="color:var(--text-soft)">${esc(item.mnemonic)}</div>
      `;
    }
  }

  function initHeroInteractiveDemo() {
    const cardEl = $("heroDemoCard");
    const nextBtn = $("btnHeroNextDemo");
    if (!cardEl || !nextBtn) return;
    renderHeroInteractiveDemo();
    cardEl.addEventListener("click", () => {
      heroDemoRevealed = !heroDemoRevealed;
      haptic("light");
      renderHeroInteractiveDemo();
      if (heroDemoRevealed) spawnXpBurst(cardEl, "+10 XP");
    });
    nextBtn.addEventListener("click", e => {
      e.stopPropagation();
      heroDemoIdx = (heroDemoIdx + 1) % HERO_DEMOS.length;
      heroDemoRevealed = false;
      haptic("light");
      renderHeroInteractiveDemo();
    });
  }

  async function initTelegramMiniApp() {
    try {
      const tg = window.Telegram && window.Telegram.WebApp;
      if (!tg) return;
      tg.ready();
      if (typeof tg.expand === "function") tg.expand();
      if (tg.colorScheme === "light" && !localStorage.getItem(THEME_KEY)) {
        document.documentElement.classList.add("light");
      }
      if (!authToken && tg.initData) {
        const { data } = await api("/api/auth/telegram", {
          method: "POST",
          body: JSON.stringify({ init_data: tg.initData }),
        });
        if (data.ok && data.token) {
          authToken = data.token;
          localStorage.setItem(TOKEN_KEY, authToken);
          currentUser = data.user;
          await syncGuestSrsToServer();
        }
      }
    } catch (e) {}
  }

  async function syncGuestSrsToServer() {
    if (!authToken) return;
    try {
      const raw = localStorage.getItem(GUEST_SRS_KEY);
      if (!raw) return;
      const all = JSON.parse(raw);
      const items = [];
      Object.keys(all || {}).forEach(did => {
        const cardMap = all[did] || {};
        Object.keys(cardMap).forEach(cid => {
          const s = cardMap[cid];
          if (s) {
            items.push({
              deck_id: Number(did),
              card_id: Number(cid),
              box: s.box ?? -1,
              starred: Boolean(s.star),
              errors: s.err || 0,
              due_step: s.due || 0,
            });
          }
        });
      });
      if (items.length) {
        const { data } = await api("/api/srs/sync", {
          method: "POST",
          body: JSON.stringify({ items }),
        });
        if (data.ok) localStorage.removeItem(GUEST_SRS_KEY);
      }
    } catch (e) {}
  }

  // ------------------------------------------------------------------
  // App Initialization & Config
  // ------------------------------------------------------------------
  async function refreshConfigState() {
    const { data } = await api("/api/config");
    if (data.ok) {
      appSettings = data.settings || appSettings;
      currentUser = data.user || null;
      pendingReceiptsCount = Number(data.pending_receipts_count || 0);
      featuredPromo = data.featured_promo || null;
      aiVisionEnabled = Boolean(data.ai_vision_enabled);
      if (!currentUser && authToken) {
        authToken = "";
        localStorage.removeItem(TOKEN_KEY);
      }
    }
    applyBrandingAndAuthUI();
  }

  async function bootApp() {
    initTheme();
    initSpotlightTracking();
    initHeroInteractiveDemo();
    await initTelegramMiniApp();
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
    document.title = `${pName} — Imtihon Bazalari & Rasmli Anki`;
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
        `Qoldi: <span class="badge badge-amber">${featuredPromo.remaining} / ${featuredPromo.max_uses} joy</span> · ` +
        `Kod: <b><code>${esc(featuredPromo.code)}</code></b>`;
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
        ? `🛡 (${pendingReceiptsCount})`
        : "🛡 Admin";
    }

    if (currentUser) {
      const shortName = currentUser.full_name.split(" ")[0];
      $("btnNavAuth").textContent = `👤 ${shortName}`;
      $("mobAccIcon").textContent = isPaid ? "💎" : "🔥";
      $("mobAccLabel").textContent = isPaid ? "Profil" : "Premium";
    } else {
      $("btnNavAuth").textContent = "👤 Kirish";
      $("mobAccIcon").textContent = "👤";
      $("mobAccLabel").textContent = "Kirish";
    }
  }

  function switchMainView(viewName) {
    clearInterval(examInterval);
    $("viewLibrary").classList.toggle("hidden", viewName !== "library");
    $("viewLeaderboard").classList.toggle("hidden", viewName !== "leaderboard");
    $("viewStudy").classList.toggle("hidden", viewName !== "study");
    $("viewAdmin").classList.toggle("hidden", viewName !== "admin");

    $("btnNavLibrary").classList.toggle("active-nav", viewName === "library" || viewName === "study");
    $("btnNavLeaderboard").classList.toggle("active-nav", viewName === "leaderboard");

    document.querySelectorAll("[data-mobnav]").forEach(btn => {
      const nav = btn.getAttribute("data-mobnav");
      btn.classList.toggle("active", nav === viewName || (viewName === "study" && nav === "library"));
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ------------------------------------------------------------------
  // Library, Course Folders & Deck Organization
  // ------------------------------------------------------------------
  const COURSE_PRESETS = ["1-kurs", "2-kurs", "3-kurs", "4-kurs", "5-kurs", "Yakuniy"];

  function subjectEmblemHTML(subject, groupName) {
    const key = ((subject || "") + "|" + (groupName || "")).toLowerCase();
    if (/anat|kardio|yurak|suyak|ichki/.test(key)) {
      return `<div class="subject-emblem" style="--emblem-bg:rgba(244,63,94,0.14); --emblem-fg:#fb7185; --emblem-border:rgba(244,63,94,0.3)">
        <svg class="ico-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/><path d="M3.22 12H9.5l1.5-3 2 5.5 1.5-2.5h4.28"/></svg>
      </div>`;
    }
    if (/gist|sitolog|embr|mikro|pat/.test(key)) {
      return `<div class="subject-emblem" style="--emblem-bg:rgba(139,92,246,0.16); --emblem-fg:#c4b5fd; --emblem-border:rgba(139,92,246,0.32)">
        <svg class="ico-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 18h8"/><path d="M3 22h18"/><path d="M14 22a7 7 0 1 0 0-14h-1"/><path d="M9 14h2"/><path d="M9 12a2 2 0 0 1-2-2V6h6v4a2 2 0 0 1-2 2Z"/><path d="M12 6V3a1 1 0 0 0-1-1H9a1 1 0 0 0-1 1v3"/></svg>
      </div>`;
    }
    if (/bio|kimyo|ferment|genet/.test(key)) {
      return `<div class="subject-emblem" style="--emblem-bg:rgba(16,185,129,0.15); --emblem-fg:#34d399; --emblem-border:rgba(16,185,129,0.3)">
        <svg class="ico-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 2v7.31"/><path d="M14 9.3V1.99"/><path d="M8.5 2h7"/><path d="M14 9.3a6.5 6.5 0 1 1-4 0"/><path d="M5.52 16h12.96"/></svg>
      </div>`;
    }
    if (/farm|dori|toksik/.test(key)) {
      return `<div class="subject-emblem" style="--emblem-bg:rgba(245,158,11,0.15); --emblem-fg:#fbbf24; --emblem-border:rgba(245,158,11,0.3)">
        <svg class="ico-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m10.5 20.5 10-10a4.95 4.95 0 1 0-7-7l-10 10a4.95 4.95 0 1 0 7 7Z"/><path d="m8.5 8.5 7 7"/></svg>
      </div>`;
    }
    return `<div class="subject-emblem">
      <svg class="ico-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><path d="M9 7h6M9 11h4"/></svg>
    </div>`;
  }

  function deckAccentGradient(subject, groupName) {
    const key = ((subject || "") + "|" + (groupName || "")).toLowerCase();
    if (/anat|kardio|yurak|suyak/.test(key)) return "linear-gradient(90deg, #f43f5e, #fb7185)";
    if (/gist|sitolog|embr/.test(key)) return "linear-gradient(90deg, #8b5cf6, #6366f1)";
    if (/bio|kimyo|ferment/.test(key)) return "linear-gradient(90deg, #10b981, #14b8a6)";
    if (/farm|dori/.test(key)) return "linear-gradient(90deg, #f59e0b, #f97316)";
    if (/pat|mikro|infek/.test(key)) return "linear-gradient(90deg, #0ea5e9, #3b82f6)";
    const palettes = [
      "linear-gradient(90deg, #3b82f6, #6366f1)",
      "linear-gradient(90deg, #8b5cf6, #ec4899)",
      "linear-gradient(90deg, #10b981, #3b82f6)",
      "linear-gradient(90deg, #06b6d4, #6366f1)",
      "linear-gradient(90deg, #f59e0b, #ef4444)",
    ];
    let h = 0;
    for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
    return palettes[h % palettes.length];
  }

  function buildProgressRingSVG(pct) {
    const r = 17;
    const circ = 2 * Math.PI * r;
    const clamped = Math.max(0, Math.min(100, pct));
    const offset = circ - (clamped / 100) * circ;
    return `
      <div class="ring-wrap" title="O'zlashtirish: ${clamped}%">
        <svg class="ring-svg" viewBox="0 0 44 44">
          <circle class="ring-bg" cx="22" cy="22" r="${r}"></circle>
          <circle class="ring-fg" cx="22" cy="22" r="${r}" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"></circle>
        </svg>
        <span class="ring-pct">${clamped}%</span>
      </div>
    `;
  }

  function collectKnownGroups() {
    const found = new Set();
    publicDecks.concat(myDecks).forEach(d => {
      const g = (d.group_name || "").trim();
      if (g) found.add(g);
    });
    const list = Array.from(found);
    const dl = $("dlCourseGroups");
    if (dl) {
      const mergedSuggestions = Array.from(new Set([...list, ...COURSE_PRESETS]));
      dl.innerHTML = mergedSuggestions.map(g => `<option value="${esc(g)}"></option>`).join("");
    }
    return list;
  }

  function renderQuickCourseChips(containerId, targetInputId) {
    const box = $(containerId);
    if (!box) return;
    const groups = Array.from(new Set([...collectKnownGroups(), ...COURSE_PRESETS])).slice(0, 8);
    box.innerHTML = groups.map(g => `
      <button type="button" class="course-pill" data-pick-group="${esc(g)}">📁 ${esc(g)}</button>
    `).join("");
    box.querySelectorAll("[data-pick-group]").forEach(btn => {
      btn.addEventListener("click", () => {
        const inp = $(targetInputId);
        if (inp) {
          inp.value = btn.getAttribute("data-pick-group") || "";
          inp.focus();
        }
      });
    });
  }

  function syncBulkDockUI() {
    const cnt = selectedDeckIds.size;
    $("btnToggleSelectMode").textContent = deckSelectMode ? `✓ Tanlash (${cnt})` : "☑ Tanlash";
    $("btnToggleSelectMode").classList.toggle("btn-violet", deckSelectMode);
    $("btnToggleSelectMode").classList.toggle("btn-outline", !deckSelectMode);
    $("bulkSelectCount").textContent = `${cnt} ta baza tanlandi`;
    $("bulkSelectDock").classList.toggle("hidden", !deckSelectMode || cnt === 0);
  }

  function updateHeroBentoMetrics() {
    const allDecks = publicDecks.concat(myDecks);
    const groups = collectKnownGroups();
    const totalMast = allDecks.reduce((acc, d) => acc + (d.mastered_cards || 0), 0);
    const totalLearn = allDecks.reduce((acc, d) => acc + (d.learning_cards || 0), 0);
    $("kpiTotalDecks").textContent = String(allDecks.length);
    $("kpiTotalGroups").textContent = String(groups.length);
    $("kpiTotalMastered").textContent = String(totalMast);
    if (!$("kpiTotalXp").getAttribute("data-from-lb")) {
      $("kpiTotalXp").textContent = String(totalMast * 10 + totalLearn * 3);
    }
  }

  async function loadLibraryDecks() {
    const { data } = await api("/api/decks");
    if (!data.ok) return;
    publicDecks = data.public_decks || [];
    myDecks = data.my_decks || [];

    const existingIds = new Set(publicDecks.concat(myDecks).map(d => d.id));
    Array.from(selectedDeckIds).forEach(id => {
      if (!existingIds.has(id)) selectedDeckIds.delete(id);
    });

    const knownGroups = collectKnownGroups();
    if (activeCourseFilter !== "__ALL__" && activeCourseFilter !== "__UNGROUPED__" && !knownGroups.includes(activeCourseFilter)) {
      activeCourseFilter = "__ALL__";
    }

    updateHeroBentoMetrics();
    renderCourseFilterPills();
    renderLibrarySections();

    const selLb = $("selLbDeckFilter");
    const prevVal = selLb.value;
    selLb.innerHTML = `<option value="">🌍 Umumiy Reyting (Barcha bazalar)</option>` +
      publicDecks.map(d => `<option value="${d.id}">📚 ${esc(d.title)}</option>`).join("") +
      myDecks.map(d => `<option value="${d.id}">📁 ${esc(d.title)}</option>`).join("");
    selLb.value = prevVal;
  }

  function renderCourseFilterPills() {
    const box = $("libCoursePills");
    if (!box) return;
    const allDecks = myDecks.concat(publicDecks);
    const counts = new Map();
    let ungroupedCnt = 0;
    allDecks.forEach(d => {
      const g = (d.group_name || "").trim();
      if (g) counts.set(g, (counts.get(g) || 0) + 1);
      else ungroupedCnt++;
    });

    const pills = [
      `<button class="course-pill ${activeCourseFilter === "__ALL__" ? "active" : ""}" data-cfilter="__ALL__">📚 Barchasi (${allDecks.length})</button>`,
    ];
    Array.from(counts.entries()).forEach(([grp, cnt]) => {
      pills.push(`<button class="course-pill ${activeCourseFilter === grp ? "active" : ""}" data-cfilter="${esc(grp)}">📁 ${esc(grp)} (${cnt})</button>`);
    });
    if (counts.size > 0 && ungroupedCnt > 0) {
      pills.push(`<button class="course-pill ${activeCourseFilter === "__UNGROUPED__" ? "active" : ""}" data-cfilter="__UNGROUPED__">📄 Guruhsiz (${ungroupedCnt})</button>`);
    }

    box.innerHTML = pills.join("");
    box.querySelectorAll("[data-cfilter]").forEach(btn => {
      btn.addEventListener("click", () => {
        activeCourseFilter = btn.getAttribute("data-cfilter") || "__ALL__";
        renderCourseFilterPills();
        renderLibrarySections();
      });
    });
  }

  function filterDecksList(list) {
    const q = (libSearchQuery || "").trim().toLowerCase();
    return list.filter(d => {
      const g = (d.group_name || "").trim();
      if (activeCourseFilter === "__UNGROUPED__" && g) return false;
      if (activeCourseFilter !== "__ALL__" && activeCourseFilter !== "__UNGROUPED__" && g !== activeCourseFilter) return false;
      if (!q) return true;
      return (
        (d.title || "").toLowerCase().includes(q) ||
        (d.subject || "").toLowerCase().includes(q) ||
        g.toLowerCase().includes(q) ||
        (d.description || "").toLowerCase().includes(q)
      );
    });
  }

  function renderGroupedDeckCollection(decks, isPersonal, sectionKey) {
    if (!decks.length) return "";
    const groupMap = new Map();
    const ungrouped = [];

    decks.forEach(d => {
      const g = (d.group_name || "").trim();
      if (g) {
        if (!groupMap.has(g)) groupMap.set(g, []);
        groupMap.get(g).push(d);
      } else {
        ungrouped.push(d);
      }
    });

    let html = "";
    groupMap.forEach((items, grp) => {
      const folderKey = `${sectionKey}:${grp}`;
      const isCollapsed = collapsedCourseFolders.has(folderKey);
      const totCards = items.reduce((s, d) => s + (d.total_cards || 0), 0);
      const totMast = items.reduce((s, d) => s + (d.mastered_cards || 0), 0);
      const totLrn = items.reduce((s, d) => s + (d.learning_cards || 0), 0);
      const pctM = Math.round((totMast / Math.max(1, totCards)) * 100);
      const pctL = Math.round((totLrn / Math.max(1, totCards)) * 100);
      const canManageFolder = items.some(d => isPersonal || d.can_edit);
      const idsAttr = items.map(d => d.id).join(",");

      html += `
        <div class="course-folder-card spotlight-surface">
          <div class="course-folder-head">
            <div class="course-folder-title-wrap">
              <div class="course-folder-icon">
                <svg class="ico-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
              </div>
              <div style="min-width:0">
                <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap">
                  <h3 style="font-size:17px; font-weight:800; letter-spacing:-0.02em">${esc(grp)}</h3>
                  <span class="badge badge-violet">${items.length} ta fan</span>
                  <span class="badge badge-muted">${totCards} savol · ${pctM}%</span>
                </div>
                <div class="progress-track" style="max-width:270px; margin-top:7px; height:6px">
                  <div class="progress-fill-green" style="width:${pctM}%"></div>
                  <div class="progress-fill-amber" style="width:${pctL}%"></div>
                </div>
              </div>
            </div>
            <div class="course-folder-actions">
              ${items.length >= 2 ? `<button class="btn btn-violet btn-sm" data-folder-merge="${esc(idsAttr)}" data-folder-name="${esc(grp)}" title="Shu papkadagi barcha fanlarni 1 ta bazaga birlashtirish">🔀 Birlashtirish</button>` : ""}
              ${canManageFolder ? `<button class="btn btn-outline btn-sm" data-folder-rename="${esc(grp)}" title="Guruh nomini tahrirlash">✎ Nomlash</button>` : ""}
              <button class="btn btn-outline btn-sm" data-folder-toggle="${esc(folderKey)}">${isCollapsed ? "▸ Ochish" : "▾ Yig'ish"}</button>
            </div>
          </div>
          <div class="deck-grid ${isCollapsed ? "hidden" : ""}">
            ${items.map(d => renderDeckCardHTML(d, isPersonal)).join("")}
          </div>
        </div>
      `;
    });

    if (ungrouped.length) {
      html += `<div class="deck-grid">${ungrouped.map(d => renderDeckCardHTML(d, isPersonal)).join("")}</div>`;
    }
    return html;
  }

  function renderLibrarySections() {
    const filteredPub = filterDecksList(publicDecks);
    const filteredMy = filterDecksList(myDecks);

    $("pubDecksCount").textContent = `${filteredPub.length} ta baza`;
    $("publicDecksGrid").innerHTML = filteredPub.length
      ? renderGroupedDeckCollection(filteredPub, false, "pub")
      : `<div class="card" style="color:var(--muted); font-size:13px">${publicDecks.length ? "Qidiruv bo'yicha umumiy baza topilmadi." : "Hozircha umumiy bazalar yo'q."}</div>`;

    const showMy = Boolean(currentUser && myDecks.length > 0);
    $("myDecksSection").classList.toggle("hidden", !showMy);
    $("myDecksGrid").innerHTML = filteredMy.length
      ? renderGroupedDeckCollection(filteredMy, true, "my")
      : (showMy ? `<div class="card" style="color:var(--muted); font-size:13px">Qidiruv bo'yicha shaxsiy baza topilmadi.</div>` : "");

    syncBulkDockUI();
    bindLibraryDeckEvents();
  }

  function bindLibraryDeckEvents() {
    document.querySelectorAll("[data-open-deck]").forEach(btn => {
      btn.addEventListener("click", () => openDeck(Number(btn.getAttribute("data-open-deck"))));
    });
    document.querySelectorAll("[data-edit-deck]").forEach(btn => {
      btn.addEventListener("click", e => {
        e.stopPropagation();
        openDeckEditModal(Number(btn.getAttribute("data-edit-deck")));
      });
    });
    document.querySelectorAll("[data-share-deck]").forEach(btn => {
      btn.addEventListener("click", e => {
        e.stopPropagation();
        const did = Number(btn.getAttribute("data-share-deck"));
        const d = myDecks.concat(publicDecks).find(x => x.id === did);
        if (d) {
          shareOrCopyUrl(d.title, `${window.location.origin}/?share=${d.share_code}`);
        }
      });
    });
    document.querySelectorAll("[data-del-deck]").forEach(btn => {
      btn.addEventListener("click", async e => {
        e.stopPropagation();
        const id = Number(btn.getAttribute("data-del-deck"));
        const yes = await uiConfirm("Ushbu bazani butunlay o'chirmoqchimisiz?", "Bazani o'chirish");
        if (!yes) return;
        const { data: res } = await api(`/api/decks/${id}`, { method: "DELETE" });
        if (res.ok) {
          selectedDeckIds.delete(id);
          showToast("🗑 Baza o'chirildi.");
          loadLibraryDecks();
        }
      });
    });
    document.querySelectorAll("[data-pick-deck]").forEach(chk => {
      chk.addEventListener("change", () => {
        const id = Number(chk.getAttribute("data-pick-deck"));
        if (chk.checked) selectedDeckIds.add(id);
        else selectedDeckIds.delete(id);
        const cardEl = chk.closest(".deck-card");
        if (cardEl) cardEl.classList.toggle("selected-deck", chk.checked);
        syncBulkDockUI();
      });
    });
    document.querySelectorAll("[data-folder-toggle]").forEach(btn => {
      btn.addEventListener("click", () => {
        const k = btn.getAttribute("data-folder-toggle");
        if (collapsedCourseFolders.has(k)) collapsedCourseFolders.delete(k);
        else collapsedCourseFolders.add(k);
        renderLibrarySections();
      });
    });
    document.querySelectorAll("[data-folder-merge]").forEach(btn => {
      btn.addEventListener("click", () => {
        const ids = (btn.getAttribute("data-folder-merge") || "").split(",").map(Number).filter(Boolean);
        const grp = btn.getAttribute("data-folder-name") || "";
        openGroupDecksModal(ids, "merge", grp);
      });
    });
    document.querySelectorAll("[data-folder-rename]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const oldGrp = btn.getAttribute("data-folder-rename") || "";
        const nextGrp = await uiPrompt(`"${oldGrp}" papkasining yangi nomini kiriting (yoki guruhdan chiqarish uchun bo'sh qoldiring):`, oldGrp);
        if (nextGrp === null) return;
        const { data } = await api("/api/decks/rename-group", {
          method: "POST",
          body: JSON.stringify({ old_group: oldGrp, new_group: nextGrp.trim() }),
        });
        if (data.ok) {
          showToast(nextGrp.trim() ? `✓ Papka "${nextGrp.trim()}" ga o'zgartirildi!` : "✓ Papka olib tashlandi.");
          loadLibraryDecks();
        } else {
          showToast(data.error || "Xatolik");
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
    const imgBadge = d.image_cards > 0
      ? `<span class="badge badge-sky">🖼 ${d.image_cards}</span>`
      : "";
    const groupBadge = (d.group_name || "").trim()
      ? `<span class="badge badge-violet">📁 ${esc(d.group_name)}</span>`
      : "";
    const accent = deckAccentGradient(d.subject, d.group_name);
    const isChecked = selectedDeckIds.has(d.id);

    return `
      <div class="deck-card ${isChecked ? "selected-deck" : ""}" style="--deck-accent: ${accent}">
        <div>
          <div class="deck-card-top">
            <div style="display:flex; gap:11px; align-items:flex-start; min-width:0; flex:1">
              ${subjectEmblemHTML(d.subject, d.group_name)}
              <div style="min-width:0; flex:1">
                <div style="display:flex; gap:5px; align-items:center; flex-wrap:wrap; margin-bottom:7px">
                  ${groupBadge}
                  <span class="badge badge-primary">${esc(d.subject || "Umumiy")}</span>
                  ${imgBadge}
                </div>
                <h3 style="font-size:15.5px; font-weight:800; line-height:1.34; letter-spacing:-0.015em; margin-bottom:4px">${esc(d.title)}</h3>
                ${d.description ? `<p style="font-size:12px; color:var(--muted); display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden">${esc(d.description)}</p>` : ""}
              </div>
            </div>
            <div style="display:flex; flex-direction:column; align-items:flex-end; gap:6px; flex-shrink:0">
              ${deckSelectMode ? `<input type="checkbox" class="deck-select-chk" data-pick-deck="${d.id}" ${isChecked ? "checked" : ""} />` : buildProgressRingSVG(pctM)}
            </div>
          </div>
        </div>

        <div style="display:flex; flex-direction:column; gap:11px">
          <div>
            <div style="display:flex; justify-content:space-between; font-size:11.5px; color:var(--muted); margin-bottom:6px">
              <span>${d.total_topics} mavzu · ${d.total_cards} savol</span>
              <span style="color:var(--green); font-weight:700">${mast}/${d.total_cards} yodlandi</span>
            </div>
            <div class="progress-track">
              <div class="progress-fill-green" style="width:${pctM}%"></div>
              <div class="progress-fill-amber" style="width:${pctL}%"></div>
            </div>
          </div>

          <div style="display:flex; gap:6px; align-items:center">
            <button class="btn btn-primary deck-start-btn" style="flex:1" data-open-deck="${d.id}">
              <span>Boshlash</span>
              <span class="arrow-glide">→</span>
            </button>
            <button class="btn btn-outline btn-icon" data-share-deck="${d.id}" title="Ulashish">
              <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>
            </button>
            ${(isPersonal || d.can_edit) ? `<button class="btn btn-outline btn-icon" data-edit-deck="${d.id}" title="Bazani tahrirlash"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg></button>` : ""}
            ${(isPersonal || d.can_edit) ? `<button class="btn btn-danger btn-icon" data-del-deck="${d.id}" title="O'chirish"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg></button>` : ""}
          </div>
        </div>
      </div>
    `;
  }

  // ------------------------------------------------------------------
  // Leaderboard
  // ------------------------------------------------------------------
  function userInitials(name) {
    const parts = String(name || "T").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "T";
    return parts.length >= 2 ? (parts[0][0] + parts[1][0]).toUpperCase() : parts[0].slice(0, 2).toUpperCase();
  }

  function avatarBg(seed) {
    const grads = [
      "linear-gradient(135deg, #3b82f6, #6366f1)",
      "linear-gradient(135deg, #8b5cf6, #ec4899)",
      "linear-gradient(135deg, #10b981, #0ea5e9)",
      "linear-gradient(135deg, #f59e0b, #ef4444)",
      "linear-gradient(135deg, #06b6d4, #3b82f6)",
    ];
    return grads[Math.abs(Number(seed || 0)) % grads.length];
  }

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
      $("kpiTotalMastered").textContent = String(myRank.mastered);
      $("kpiTotalXp").textContent = String(myRank.xp);
      $("kpiTotalXp").setAttribute("data-from-lb", "1");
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
        <div style="display:flex; align-items:center; gap:9px; min-width:0">
          <span style="font-weight:800; width:30px; font-size:12px">${rankMedal(u.rank)}</span>
          <span class="avatar-circle" style="background:${avatarBg(u.user_id || u.rank)}">${esc(userInitials(u.full_name))}</span>
          <div style="min-width:0">
            <div style="font-weight:700; white-space:nowrap; overflow:hidden; text-overflow:ellipsis">
              ${esc(u.full_name)} ${u.is_paid ? "💎" : ""}
            </div>
            <div style="font-size:10.5px; color:var(--muted)">⚡ ${u.xp} XP</div>
          </div>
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

    const podium = $("lbPodium");
    if (!leaders.length) {
      podium.innerHTML = "";
      $("lbFullTableBody").innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--muted); padding:24px">Hali hech kim bu bo'limda savol yodlamagan. Birinchi bo'ling!</td></tr>`;
      return;
    }

    const top3 = leaders.slice(0, 3);
    const podiumOrder = top3.length === 3 ? [top3[1], top3[0], top3[2]] : top3;
    podium.innerHTML = podiumOrder.map(u => `
      <div class="podium-card podium-${u.rank}">
        <div style="font-size:28px; margin-bottom:6px">${u.rank === 1 ? "👑" : u.rank === 2 ? "🥈" : "🥉"}</div>
        <div class="avatar-circle avatar-lg" style="background:${avatarBg(u.user_id || u.rank)}">${esc(userInitials(u.full_name))}</div>
        <div style="font-weight:800; font-size:16px">${esc(u.full_name)} ${u.is_paid ? "💎" : ""}</div>
        <div style="font-size:22px; font-weight:900; color:var(--green); margin:6px 0">${u.mastered} ta yodlangan</div>
        <div style="display:flex; justify-content:center; gap:6px; flex-wrap:wrap; margin-top:4px">
          <span class="badge badge-amber">⚡ ${u.xp} XP</span>
          <span class="badge badge-muted">${u.learning} jarayonda</span>
        </div>
      </div>
    `).join("");

    $("lbFullTableBody").innerHTML = leaders.map(u => `
      <tr style="${u.is_me ? "background:var(--primary-soft); font-weight:700" : ""}">
        <td><b>${rankMedal(u.rank)}</b></td>
        <td>${esc(u.full_name)} ${u.is_paid ? '<span class="badge badge-amber">💎</span>' : ""} ${u.is_me ? '<span class="badge badge-primary">Siz</span>' : ""}</td>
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

  async function openDeck(deckId, keepTopicId = 0) {
    const { data } = await api(`/api/decks/${deckId}`);
    if (!data.ok) {
      showToast(data.error || "Bazani ochishda xatolik");
      return;
    }
    mountDeckWorkspace(data, keepTopicId);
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

  function mountDeckWorkspace(payload, keepTopicId = 0) {
    activeDeckData = payload;
    loadGuestSrsForDeck(payload.deck.id, payload.cards);
    selectedTopicId = keepTopicId && payload.topics.some(t => t.id === keepTopicId) ? keepTopicId : 0;
    sessionRight = 0;
    sessionTotal = 0;

    $("studyDeckTitle").textContent = payload.deck.title;
    $("studyDeckSubject").textContent = payload.deck.subject || "Umumiy";
    const grp = (payload.deck.group_name || "").trim();
    $("studyDeckGroupBadge").textContent = grp ? `📁 ${grp}` : "";
    $("studyDeckGroupBadge").classList.toggle("hidden", !grp);
    const imgMeta = payload.deck.image_cards > 0 ? ` · 🖼 ${payload.deck.image_cards} rasmli` : "";
    $("studyDeckMeta").textContent = `${payload.topics.length} mavzu · ${payload.cards.length} savol${imgMeta}`;

    $("btnStudyEditDeck").classList.toggle("hidden", !payload.deck.can_edit);
    $("btnAddCardToDeck").classList.toggle("hidden", !payload.deck.can_edit);
    $("btnAnkiAddImgEmpty").classList.toggle("hidden", !payload.deck.can_edit);
    updateDeckAiButtonUI();

    const showDemo = !payload.has_full_access && payload.locked_count > 0;
    $("demoBanner").classList.toggle("hidden", !showDemo);
    $("demoLimitNum").textContent = payload.demo_limit;
    $("demoLockedNum").textContent = payload.locked_count;

    $("topicsAsideBox").classList.add("mobile-collapsed");
    switchMainView("study");
    renderTopicsSidebar();
    setStudyMode(studyMode || "anki");
  }

  let deckAiBatchRunning = false;

  function canRunDeckAiBatch() {
    if (!activeDeckData || !currentUser || !aiVisionEnabled) return false;
    return Boolean(currentUser.is_admin || (activeDeckData.deck.can_edit && currentUser.is_paid));
  }

  function updateDeckAiButtonUI() {
    const btn = $("btnDeckAiBatch");
    if (!btn) return;
    if (!canRunDeckAiBatch()) {
      btn.classList.add("hidden");
      return;
    }
    btn.classList.remove("hidden");
    if (deckAiBatchRunning) return;
    const pool = activeDeckData.cards.filter(c => !c.locked && (selectedTopicId === 0 || c.topic_id === selectedTopicId));
    const ready = pool.filter(c => Boolean(c.x)).length;
    if (pool.length > 0 && ready >= pool.length) {
      btn.textContent = `✅ AI Logika (${ready}/${pool.length})`;
    } else {
      btn.textContent = `🤖 AI Logika (${ready}/${pool.length})`;
    }
  }

  async function runDeckAiBatchInStudy() {
    if (!activeDeckData || !canRunDeckAiBatch()) return;
    const btn = $("btnDeckAiBatch");
    if (deckAiBatchRunning) {
      deckAiBatchRunning = false;
      btn.textContent = "⏹ To'xtatilmoqda...";
      return;
    }

    const deckId = activeDeckData.deck.id;
    const topicFilter = selectedTopicId;
    const pool = activeDeckData.cards.filter(c => !c.locked && (topicFilter === 0 || c.topic_id === topicFilter));
    const missing = pool.filter(c => !c.x).length;
    if (missing === 0) {
      showToast("✅ Tanlangan barcha savollarda AI yodlash logikasi allaqachon tayyor!");
      return;
    }

    deckAiBatchRunning = true;
    let strikes = 0;

    while (deckAiBatchRunning && activeDeckData && activeDeckData.deck.id === deckId) {
      const { data } = await api(`/api/decks/${deckId}/explain-batch`, {
        method: "POST",
        body: JSON.stringify({ topic_id: topicFilter }),
      });
      if (!data.ok) {
        showToast(data.error || "AI xatoligi yuz berdi");
        break;
      }
      const doneSoFar = data.total - data.remaining;
      btn.textContent = `⏳ AI: ${doneSoFar}/${data.total} (To'xtatish)`;
      if (data.remaining === 0) {
        showToast(`🎉 Barcha ${data.total} ta savol uchun alohida AI yodlash logikasi yaratildi!`);
        break;
      }
      if (data.done === 0) {
        strikes++;
        if (strikes >= 3) {
          showToast(`⚠️ AI kalitlar vaqtincha band (${doneSoFar}/${data.total}). Birozdan so'ng davom ettiring.`);
          break;
        }
        await new Promise(r => setTimeout(r, 3500));
      } else {
        strikes = 0;
      }
    }

    deckAiBatchRunning = false;
    if (activeDeckData && activeDeckData.deck.id === deckId) {
      // Refresh deck data in-place so all newly generated explanations appear immediately!
      const prevMode = studyMode;
      const prevQIdx = qIdx;
      const { data: fresh } = await api(`/api/decks/${deckId}`);
      if (fresh.ok) {
        activeDeckData = fresh;
        updateDeckAiButtonUI();
        rebuildStudyQueue();
        qIdx = Math.min(prevQIdx, Math.max(0, studyQueue.length - 1));
        studyMode = prevMode;
        renderStudySubView();
      } else {
        updateDeckAiButtonUI();
      }
    }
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
    $("mobActiveTopicLabel").textContent = selectedTopicId === 0
      ? `📚 Barcha mavzular (${allMast}/${cards.length})`
      : `📂 ${getTopicTitle(selectedTopicId)}`;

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
      const hasImgs = tCards.some(c => cardHasAnyImage(c));
      html += `
        <div style="display:flex; gap:4px; align-items:center">
          <button class="topic-item ${selectedTopicId === t.id ? "active" : ""}" data-tid="${t.id}" style="flex:1; min-width:0">
            <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap">${allLocked ? "🔒 " : ""}${hasImgs ? "🖼 " : ""}${esc(t.title)}</span>
            <span class="badge badge-muted">${tMast}/${tCards.length}</span>
          </button>
          ${deck.can_edit ? `<button class="btn btn-outline btn-sm" style="padding:7px 8px" data-edit-tid="${t.id}" title="Mavzu nomini o'zgartirish">✎</button>` : ""}
        </div>
      `;
    });

    const listEl = $("topicsSidebarList");
    listEl.innerHTML = html;

    listEl.querySelectorAll("[data-tid]").forEach(btn => {
      btn.addEventListener("click", () => {
        selectedTopicId = Number(btn.getAttribute("data-tid"));
        $("topicsAsideBox").classList.add("mobile-collapsed");
        renderTopicsSidebar();
        updateDeckAiButtonUI();
        rebuildStudyQueue();
      });
    });

    listEl.querySelectorAll("[data-edit-tid]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const tid = Number(btn.getAttribute("data-edit-tid"));
        const tObj = activeDeckData.topics.find(x => x.id === tid);
        const nextName = await uiPrompt("Mavzu nomini tahrirlang:", tObj ? tObj.title : "");
        if (!nextName || !nextName.trim()) return;
        const { data } = await api(`/api/topics/${tid}`, {
          method: "PATCH",
          body: JSON.stringify({ title: nextName.trim() }),
        });
        if (data.ok && tObj) {
          tObj.title = nextName.trim();
          renderTopicsSidebar();
          renderStudySubView();
          showToast("✓ Mavzu nomi yangilandi!");
        }
      });
    });
  }

  function rebuildStudyQueue() {
    if (!activeDeckData) return;
    const pool = activeDeckData.cards.filter(c => selectedTopicId === 0 || c.topic_id === selectedTopicId);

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

    if (qType === "images") {
      working = working.filter(c => cardHasAnyImage(c));
    } else if (qType === "mistakes") {
      working = working.filter(c => c.srs.err > 0 || (c.srs.box >= 0 && c.srs.box < 2));
    } else if (qType === "starred") {
      working = working.filter(c => c.srs.star);
    } else if (qType === "unmastered") {
      working = working.filter(c => c.srs.box < 3);
    }

    if (qType === "srs") {
      working.sort((a, b) => {
        const rank = s => {
          if (s.box >= 0 && s.box < 3 && isSrsDue(s)) return 0;
          if (s.box === -1) return 1;
          if (s.box < 3) return 2;
          return 3;
        };
        const ra = rank(a.srs), rb = rank(b.srs);
        if (ra !== rb) return ra - rb;
        if ((a.srs.due || 0) !== (b.srs.due || 0)) return (a.srs.due || 0) - (b.srs.due || 0);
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

  function requeueCardSoon(card, offset = 3) {
    // Move existing reference forward without creating duplicates
    const curPos = studyQueue.indexOf(card);
    if (curPos === -1 || studyQueue.length <= 1) return;
    studyQueue.splice(curPos, 1);
    const insertAt = Math.min(studyQueue.length, curPos + offset);
    studyQueue.splice(insertAt, 0, card);
    // Because we removed at curPos, qIdx now already points to the next card!
    qIdx = curPos >= studyQueue.length ? 0 : curPos;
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
  // Visual Stage Renderer (Question Image + Image Occlusion Masks — NO direct tap zoom!)
  // ------------------------------------------------------------------
  function renderCardVisualStage(containerId, card, isAnswerRevealed, allowPeekToggle = false) {
    const wrap = $(containerId);
    if (!wrap) return;
    if (!card || !card.img) {
      wrap.innerHTML = "";
      wrap.classList.add("hidden");
      return;
    }

    wrap.classList.remove("hidden");
    const occlusions = Array.isArray(card.occlusions) ? card.occlusions : [];
    const showUncovered = Boolean(isAnswerRevealed || ankiPeekOcclusion);

    const masksHtml = occlusions.map((m, idx) => {
      const left = (Number(m.x || 0) * 100).toFixed(2) + "%";
      const top = (Number(m.y || 0) * 100).toFixed(2) + "%";
      const width = (Number(m.w || 0.1) * 100).toFixed(2) + "%";
      const height = (Number(m.h || 0.08) * 100).toFixed(2) + "%";
      const cls = showUncovered ? "revealed" : "covered";
      const lbl = showUncovered ? "" : `? #${esc(m.label || idx + 1)}`;
      return `<div class="occl-mask ${cls}" style="left:${left};top:${top};width:${width};height:${height}">${lbl}</div>`;
    }).join("");

    const controlsHtml = (allowPeekToggle && occlusions.length > 0) ? `
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap; justify-content:center">
        <button class="btn btn-outline btn-sm" data-toggle-peek>
          ${showUncovered ? "🙈 Stikerni yopish" : `👁 Yashirilgan joyni ochish (${occlusions.length})`}
        </button>
      </div>
    ` : "";

    wrap.innerHTML = `
      <div class="visual-stage">
        <img src="${esc(card.img)}" alt="Savol rasmi" />
        ${masksHtml}
      </div>
      ${controlsHtml}
    `;

    const peekBtn = wrap.querySelector("[data-toggle-peek]");
    if (peekBtn) {
      peekBtn.addEventListener("click", () => {
        ankiPeekOcclusion = !ankiPeekOcclusion;
        renderCardVisualStage(containerId, card, isAnswerRevealed, allowPeekToggle);
      });
    }
  }

  function findPrimaryZoomSrcForCard(card) {
    if (!card) return "";
    if (card.img) return card.img;
    const allOpts = (card.c || []).concat(card.w || []);
    for (const t of allOpts) {
      const m = /\[img:(\/api\/media\/\d+)\]/.exec(String(t || ""));
      if (m) return m[1];
    }
    return "";
  }

  // ------------------------------------------------------------------
  // SUB-MODE A: ANKI FLASHCARD
  // ------------------------------------------------------------------
  function renderAnkiCard() {
    const card = currentStudyCard();
    const isEmpty = !card;
    $("ankiEmptyState").classList.toggle("hidden", !isEmpty);
    $("ankiActiveBody").classList.toggle("hidden", isEmpty);
    if (isEmpty) {
      const qType = $("selStudyQueue").value;
      $("ankiEmptyMsg").textContent = qType === "images"
        ? "🖼 Ushbu bazada hozircha rasmli savollar yo'q."
        : "🎉 Tanlangan navbatda savol qolmadi!";
      return;
    }

    ankiRevealed = false;
    ankiShowWrong = false;
    ankiPeekOcclusion = false;

    const canEdit = Boolean(activeDeckData && activeDeckData.deck.can_edit);
    const zoomSrc = findPrimaryZoomSrcForCard(card);
    $("btnAnkiZoom").classList.toggle("hidden", !zoomSrc);
    $("btnAnkiEditCard").classList.toggle("hidden", !canEdit);
    $("btnAnkiOcclude").classList.toggle("hidden", !(canEdit && card.img));
    if (canEdit && card.img) {
      const ocCnt = (card.occlusions || []).length;
      $("btnAnkiOcclude").textContent = ocCnt > 0 ? `🎭 Yashirish (${ocCnt})` : "🎭 Yashirish";
    }

    const showHint = $("chkHintCount").checked;
    $("ankiPosBadge").textContent = `#${card.pos} (${qIdx + 1}/${studyQueue.length})`;
    $("ankiTopicBadge").textContent = getTopicTitle(card.topic_id);
    $("ankiAnsCountBadge").classList.toggle("hidden", !showHint);
    $("ankiAnsCountBadge").textContent = `${card.c.length} ta javob`;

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

    $("btnAnkiStar").textContent = card.srs.star ? "⭐" : "☆";
    $("ankiQText").textContent = card.q;

    renderCardVisualStage("ankiVisualWrap", card, false, true);

    $("ankiFrontBtnWrap").classList.remove("hidden");
    $("ankiBackWrap").classList.add("hidden");

    $("ankiCorrectBox").innerHTML = card.c.map(a => `
      <div class="ans-correct"><span style="color:var(--green); font-weight:900">+</span>${renderRichOptionHTML(a)}</div>
    `).join("");

    if (card.n) {
      $("ankiNoteAlert").textContent = card.n;
      $("ankiNoteAlert").classList.remove("hidden");
    } else {
      $("ankiNoteAlert").classList.add("hidden");
    }

    $("ankiWrongBox").classList.add("hidden");
    $("ankiExplainBox").innerHTML = card.x ? explainHTML(card.x, card.id) : "";
    if (card.w && card.w.length > 0) {
      $("btnAnkiToggleWrong").classList.remove("hidden");
      $("btnAnkiToggleWrong").textContent = `Noto'g'ri variantlarni ko'rish (- ${card.w.length} ta)`;
    } else {
      $("btnAnkiToggleWrong").classList.add("hidden");
    }
    $("ankiWrongBox").innerHTML = (card.w || []).map(a => `
      <div class="ans-wrong"><span style="color:var(--rose); font-weight:900">−</span>${renderRichOptionHTML(a)}</div>
    `).join("");

    bindInlineOptionZooms($("ankiBackWrap"));
  }

  function bindInlineOptionZooms(rootEl) {
    // Direct tap-to-zoom on images disabled by design; use dedicated 🔍 Zoom buttons instead!
    if (!rootEl) return;
    rootEl.querySelectorAll("[data-btn-zoom]").forEach(btn => {
      btn.addEventListener("click", e => {
        e.stopPropagation();
        openImageZoom(btn.getAttribute("data-btn-zoom"), btn.getAttribute("data-zoom-title") || "Savol rasmi");
      });
    });
  }

  function explainHTML(x, regenCardId = 0) {
    const canRegen = Boolean(regenCardId && activeDeckData && activeDeckData.deck.can_edit && currentUser);
    const wrongList = (x.wrong || []).map(w => `<li style="margin-bottom:4px">${esc(w)}</li>`).join("");
    return `
      <div class="ai-logic-vault">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px">
          <div style="display:flex; align-items:center; gap:6px; font-size:11.5px; font-weight:800; color:#a5b4fc; letter-spacing:0.03em">
            <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg>
            <span>AI VIZUAL YODLASH LOGIKASI</span>
          </div>
          ${canRegen ? `<button class="btn btn-outline btn-sm" style="padding:3px 9px; font-size:11px" data-regen-exp="${regenCardId}" title="AI orqali yangi yodlash logikasi yozdirish">↻ Yangilash</button>` : ""}
        </div>
        <div style="line-height:1.52"><b>🎯 Kalit belgi va Nega to'g'ri:</b> ${esc(x.why)}</div>
        ${x.visual_tip ? `<div style="padding:10px 12px; border-radius:11px; background:var(--sky-soft); border:1px solid rgba(14,165,233,0.38)"><b>👁 Rasmda 2 soniyada tanish siri:</b> ${esc(x.visual_tip)}</div>` : ""}
        ${x.mnemonic ? `<div style="padding:10px 12px; border-radius:11px; background:var(--green-soft); border:1px solid rgba(16,185,129,0.38)"><b>🧠 Oson yodlash (Assotsiatsiya):</b> ${esc(x.mnemonic)}</div>` : ""}
        ${wrongList ? `<div style="color:var(--muted); font-size:12.5px"><b>Chalg'ituvchi variantlar tahlili:</b><ul style="margin:5px 0 0 18px">${wrongList}</ul></div>` : ""}
      </div>`;
  }

  function bindRegenButtonInBox(box, boxId, card) {
    if (!box || !card) return;
    const btn = box.querySelector("[data-regen-exp]");
    if (btn) {
      btn.addEventListener("click", () => requestCardExplanation(boxId, card, true));
    }
  }

  async function requestCardExplanation(boxId, card, force = false) {
    const box = $(boxId);
    if (!box || !card) return;
    if (!currentUser) {
      openAuthModal(false);
      showToast("AI yodlash logikasini ochish uchun tizimga kiring!");
      return;
    }
    box.innerHTML = `<div style="padding:11px 14px; border-radius:11px; border:1px dashed var(--primary); background:var(--primary-soft); font-size:12.5px">⏳ AI ${card.img ? "rasm, sxema raqamlari va savol kalitini" : "savolni"} tahlil qilib, alohida yodlash logikasini tayyorlamoqda...</div>`;
    const { data } = await api("/api/cards/explain", {
      method: "POST",
      body: JSON.stringify({ card_id: card.id, force }),
    });
    if (data.ok && data.x) {
      card.x = data.x;
      updateDeckAiButtonUI();
      if ($(boxId)) {
        $(boxId).innerHTML = explainHTML(data.x, card.id);
        bindRegenButtonInBox($(boxId), boxId, card);
      }
    } else {
      box.innerHTML = `<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap"><span style="font-size:12px; color:var(--rose)">${esc(data.error || "AI vaqtincha band")}</span><button class="btn btn-outline btn-sm" data-explain-retry>↻ Qayta urinish</button></div>`;
      const rb = box.querySelector("[data-explain-retry]");
      if (rb) rb.addEventListener("click", () => requestCardExplanation(boxId, card, force));
    }
  }

  function renderExplainBox(boxId, card, autoFetch = false) {
    const box = $(boxId);
    if (!box) return;
    if (!card) { box.innerHTML = ""; return; }
    if (card.x) {
      box.innerHTML = explainHTML(card.x, card.id);
      bindRegenButtonInBox(box, boxId, card);
      return;
    }
    if (!currentUser) {
      box.innerHTML = `<div style="font-size:12.5px; color:var(--muted)">💡 AI tushuntirish va vizual yodlash sirini ko'rish uchun tizimga kiring.</div>`;
      return;
    }
    if (autoFetch) {
      requestCardExplanation(boxId, card, false);
      return;
    }
    box.innerHTML = `<button class="btn btn-outline btn-sm" data-explain-btn>💡 Shu savolga yodlash logikasi yaratish</button>`;
    box.querySelector("[data-explain-btn]").addEventListener("click", () => requestCardExplanation(boxId, card, false));
  }

  function revealAnkiCard() {
    if (ankiRevealed) return;
    ankiRevealed = true;
    haptic("light");
    $("ankiFrontBtnWrap").classList.add("hidden");
    $("ankiBackWrap").classList.remove("hidden");
    renderCardVisualStage("ankiVisualWrap", currentStudyCard(), true, true);
    renderExplainBox("ankiExplainBox", currentStudyCard(), true);
  }

  function gradeAnkiCard(grade) {
    const card = currentStudyCard();
    if (!card) return;
    sessionTotal++;
    const now = nowSec();
    let requeued = false;

    if (grade === 0) {
      haptic("warning");
      card.srs.box = 0;
      card.srs.err = (card.srs.err || 0) + 1;
      card.srs.due = now + 90; // review again in 1.5 min
      saveCardSrs(card);
      requeueCardSoon(card, 3);
      requeued = true;
    } else if (grade === 1) {
      haptic("light");
      card.srs.box = 1;
      card.srs.due = now + 600; // 10 min
      sessionRight++;
      saveCardSrs(card);
    } else if (grade === 2) {
      haptic("success");
      card.srs.box = Math.min(3, Math.max(1, card.srs.box) + 1);
      card.srs.due = now + (card.srs.box >= 3 ? 86400 : 3600);
      sessionRight++;
      saveCardSrs(card);
    } else {
      haptic("success");
      card.srs.box = 3;
      card.srs.err = 0;
      card.srs.due = now + 3 * 86400;
      sessionRight++;
      saveCardSrs(card);
      const easyBtn = document.querySelector('[data-agrade="3"]');
      if (easyBtn) spawnXpBurst(easyBtn, "+10 XP");
    }

    renderTopicsSidebar();
    updateStudyStatsUI();

    if (!requeued) {
      qIdx++;
    }
    if (qIdx >= studyQueue.length) rebuildStudyQueue();
    else renderAnkiCard();
  }

  // ------------------------------------------------------------------
  // SUB-MODE B: PRACTICE QUIZ (SHUFFLED + VISUAL STAGE)
  // ------------------------------------------------------------------
  function renderPracticeQuiz() {
    const card = currentStudyCard();
    const canEdit = Boolean(activeDeckData && activeDeckData.deck.can_edit);
    const zoomSrc = findPrimaryZoomSrcForCard(card);
    $("btnQuizZoom").classList.toggle("hidden", !zoomSrc);
    $("btnQuizEditCard").classList.toggle("hidden", !(canEdit && card));

    if (!card || !(card.w && card.w.length > 0)) {
      $("quizVisualWrap").classList.add("hidden");
      $("quizQText").textContent = card
        ? "📖 Bu og'zaki / javobsiz savollar bazasi — uni 🗂 Anki rejimida AI javob bilan yodlang!"
        : "Tanlangan filtr bo'yicha savollar qolmadi.";
      $("quizOptsList").innerHTML = card
        ? `<button class="btn btn-primary" id="btnSwitchQuizToAnki">🗂 Anki Kartochka rejimiga o'tish</button>`
        : "";
      const swBtn = $("btnSwitchQuizToAnki");
      if (swBtn) swBtn.addEventListener("click", () => setStudyMode("anki"));
      $("quizFeedbackBox").classList.add("hidden");
      $("quizExplainBox").innerHTML = "";
      $("btnQuizCheck").classList.add("hidden");
      $("btnQuizNext").classList.add("hidden");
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
    $("btnQuizStar").textContent = card.srs.star ? "⭐" : "☆ Saqlash";

    renderCardVisualStage("quizVisualWrap", card, false, false);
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
          statusRight = `<span style="margin-left:auto; font-size:12px; color:var(--green); flex-shrink:0">To'g'ri ✓</span>`;
        } else if (opt.ok && !picked) {
          cls = "right-missed";
          keyLabel = "+";
          statusRight = `<span style="margin-left:auto; font-size:12px; color:var(--amber); flex-shrink:0">Qolib ketdi!</span>`;
        } else if (!opt.ok && picked) {
          cls = "wrong-picked";
          keyLabel = "−";
          statusRight = `<span style="margin-left:auto; font-size:12px; color:var(--rose); flex-shrink:0">Xato ✕</span>`;
        }
      }

      return `
        <button class="quiz-option ${cls}" data-qopt="${idx}">
          <span class="opt-key">${keyLabel}</span>
          ${renderRichOptionHTML(opt.text)}
          ${statusRight}
        </button>
      `;
    }).join("");

    bindInlineOptionZooms($("quizOptsList"));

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
    sessionTotal++;

    const perfect = quizShuffled.every((opt, idx) => opt.ok === quizPicked.has(idx));
    const fb = $("quizFeedbackBox");
    fb.classList.remove("hidden");

    if (perfect) {
      haptic("success");
      sessionRight++;
      card.srs.box = Math.min(3, card.srs.box < 0 ? 1 : card.srs.box + 1);
      card.srs.due = nowSec() + 3600;
      fb.style.background = "var(--green-soft)";
      fb.style.border = "1px solid var(--green)";
      fb.innerHTML = `<b style="color:var(--green)">✓ 100% To'g'ri! (+XP Reytingga qo'shildi)</b>`;
      spawnXpBurst(fb, "+10 XP");
      saveCardSrs(card);
    } else {
      haptic("error");
      card.srs.box = 0;
      card.srs.err = (card.srs.err || 0) + 1;
      card.srs.due = nowSec() + 90;
      fb.style.background = "var(--rose-soft)";
      fb.style.border = "1px solid var(--rose)";
      fb.innerHTML = `<b style="color:var(--rose)">✕ Xato — savol Qiyin/Xatolar navbatiga tushdi.</b>`;
      saveCardSrs(card);
    }

    renderCardVisualStage("quizVisualWrap", card, true, false);
    renderTopicsSidebar();
    updateStudyStatsUI();
    drawPracticeQuizOptions();
    renderExplainBox("quizExplainBox", card, true);

    $("btnQuizCheck").classList.add("hidden");
    $("btnQuizNext").classList.remove("hidden");
  }

  // ------------------------------------------------------------------
  // SUB-MODE C: TIMED EXAM SIMULATOR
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
    const unlocked = activeDeckData.cards.filter(c => !c.locked && (c.w && c.w.length > 0) && (selectedTopicId === 0 || c.topic_id === selectedTopicId));
    if (!unlocked.length) {
      const hasAnyUnlocked = activeDeckData.cards.some(c => !c.locked && (selectedTopicId === 0 || c.topic_id === selectedTopicId));
      if (hasAnyUnlocked) {
        showToast("📖 Og'zaki / javobsiz savollar bazasini 🗂 Anki rejimida yodlang!");
        setStudyMode("anki");
      } else {
        openPayModal();
      }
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
    const zoomSrc = findPrimaryZoomSrcForCard(item.card);
    $("btnExamZoom").classList.toggle("hidden", !zoomSrc);
    $("examProgressBadge").textContent = `Savol: ${examPos + 1} / ${examQuestions.length} (${item.card.c.length} ta javob)`;
    renderCardVisualStage("examVisualWrap", item.card, false, false);
    $("examQText").textContent = item.card.q;

    const single = item.card.c.length === 1;
    $("examOptsList").innerHTML = item.opts.map((o, idx) => `
      <button class="quiz-option ${item.picked.has(idx) ? "picked" : ""}" data-eopt="${idx}">
        <span class="opt-key">${item.picked.has(idx) ? "✓" : idx + 1}</span>
        ${renderRichOptionHTML(o.text)}
      </button>
    `).join("");

    bindInlineOptionZooms($("examOptsList"));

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
    const grade = pct >= 86 ? "5 (A'lo)" : pct >= 71 ? "4 (Yaxshi)" : pct >= 56 ? "3 (Qoniqarli)" : "2 (Qayta topshiring)";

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
          ${m.item.card.img ? `
            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px; margin-bottom:8px">
              <img src="${esc(m.item.card.img)}" class="opt-inline-img" style="max-height:150px" alt="Rasm" />
              <button class="btn btn-outline btn-sm" data-btn-zoom="${esc(m.item.card.img)}" data-zoom-title="${esc(m.item.card.q)}">🔍 Zoom</button>
            </div>
          ` : ""}
          <div style="font-weight:700; margin-bottom:6px">#${m.num}. ${esc(m.item.card.q)}</div>
          ${m.item.card.c.map(a => `<div style="font-size:13px; color:var(--green); font-weight:600; display:flex; gap:6px"><span>+</span>${renderRichOptionHTML(a)}</div>`).join("")}
          ${m.item.card.x ? `<div style="margin-top:8px; font-size:12.5px; color:var(--muted)"><b>🧠 Yodlash:</b> ${esc(m.item.card.x.visual_tip || m.item.card.x.mnemonic || m.item.card.x.why)}</div>` : ""}
        </div>
      `).join("")}
    `;
    bindInlineOptionZooms(resEl);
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
    const onlyImg = $("chkStudyOnlyImg").checked;
    const showWrong = $("chkStudyShowWrong").checked;
    const canEdit = Boolean(activeDeckData.deck.can_edit);

    let list = activeDeckData.cards.filter(c => !c.locked && (selectedTopicId === 0 || c.topic_id === selectedTopicId));

    if (onlyImg) {
      list = list.filter(c => cardHasAnyImage(c));
    }
    if (q) {
      list = list.filter(c =>
        c.q.toLowerCase().includes(q) ||
        c.c.some(a => a.toLowerCase().includes(q)) ||
        c.w.some(a => a.toLowerCase().includes(q))
      );
    }

    const box = $("studyBrowseList");
    box.innerHTML = list.map(c => `
      <div style="padding:14px; border-radius:12px; background:var(--bg); border:1px solid var(--border)">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:8px; flex-wrap:wrap">
          <div style="display:flex; gap:6px; align-items:center; flex-wrap:wrap">
            <span class="badge badge-muted">#${c.pos} · ${esc(getTopicTitle(c.topic_id))}</span>
            ${c.img ? '<span class="badge badge-sky">🖼 Rasmli</span>' : ""}
            ${(c.occlusions && c.occlusions.length) ? `<span class="badge badge-amber">🎭 ${c.occlusions.length} stiker</span>` : ""}
          </div>
          <div style="display:flex; gap:6px">
            ${c.img ? `<button class="btn btn-outline btn-sm" data-btn-zoom="${esc(c.img)}" data-zoom-title="${esc(c.q)}">🔍 Zoom</button>` : ""}
            ${canEdit ? `<button class="btn btn-outline btn-sm" data-browse-edit="${c.id}">✎ Tahrirlash</button>` : ""}
          </div>
        </div>
        ${c.img ? `<img src="${esc(c.img)}" class="opt-inline-img" style="max-width:260px; max-height:170px; margin-bottom:8px" loading="lazy" alt="Savol rasmi" />` : ""}
        <div style="font-weight:700; font-size:14.5px; margin-bottom:8px">${esc(c.q)}</div>
        ${c.c.map(a => `<div style="font-size:13px; color:var(--green); font-weight:600; display:flex; gap:6px; margin-bottom:3px"><span>+</span>${renderRichOptionHTML(a)}</div>`).join("")}
        ${showWrong ? c.w.map(a => `<div style="font-size:12.5px; color:var(--muted); display:flex; gap:6px; margin-top:2px"><span>−</span>${renderRichOptionHTML(a)}</div>`).join("") : ""}
        <div id="browseExp_${c.id}" style="margin-top:10px">
          ${c.x
            ? explainHTML(c.x, c.id)
            : `<button class="btn btn-outline btn-sm" data-browse-explain="${c.id}">💡 Shu savolga yodlash logikasi</button>`}
        </div>
      </div>
    `).join("") || `<div style="color:var(--muted); font-size:13px; padding:12px">Hech narsa topilmadi.</div>`;

    bindInlineOptionZooms(box);
    box.querySelectorAll("[data-browse-explain]").forEach(btn => {
      btn.addEventListener("click", () => {
        const cid = Number(btn.getAttribute("data-browse-explain"));
        const found = activeDeckData.cards.find(x => x.id === cid);
        if (found) requestCardExplanation(`browseExp_${cid}`, found, false);
      });
    });
    box.querySelectorAll("[data-regen-exp]").forEach(btn => {
      btn.addEventListener("click", () => {
        const cid = Number(btn.getAttribute("data-regen-exp"));
        const found = activeDeckData.cards.find(x => x.id === cid);
        if (found) requestCardExplanation(`browseExp_${cid}`, found, true);
      });
    });
    box.querySelectorAll("[data-browse-edit]").forEach(btn => {
      btn.addEventListener("click", () => {
        const cid = Number(btn.getAttribute("data-browse-edit"));
        const found = activeDeckData.cards.find(x => x.id === cid);
        if (found) openCardEditModal(found);
      });
    });
  }

  // ------------------------------------------------------------------
  // Universal Baza & Photo-Test Studio Upload Wizard
  // ------------------------------------------------------------------
  function setUploadSourceTab(tab) {
    uploadSourceTab = tab;
    document.querySelectorAll("[data-upsrc]").forEach(b => {
      b.classList.toggle("active", b.getAttribute("data-upsrc") === tab);
    });
    $("upStep2").classList.add("hidden");
    $("upStep1").classList.toggle("hidden", tab !== "doc");
    $("upPhotoStep").classList.toggle("hidden", tab !== "photo");
  }

  function openUploadModal(initialTab = "doc", appendDeckObj = null) {
    if (!currentUser) {
      openAuthModal(true);
      showToast("💎 Baza yuklash faqat PRO obunachilar uchun! Avval tizimga kiring.");
      return;
    }
    if (!currentUser.is_paid && !currentUser.is_admin) {
      openPayModal(featuredPromo ? featuredPromo.code : "");
      showToast("💎 Baza yuklash faqat PRO obunasi borlar uchun ochiq!");
      return;
    }
    appendTargetDeckId = appendDeckObj ? Number(appendDeckObj.id) : 0;
    $("uploadModalTitle").textContent = appendDeckObj
      ? `➕ Bazaga qo'shimcha savol qo'shish: ${appendDeckObj.title}`
      : "➕ Yangi Test yoki Rasmli Baza Yaratish";
    pendingUploadFile = null;
    pendingScannedPdf = null;
    photoDrafts = [];
    $("inpBazaFile").value = "";
    $("inpRawBaza").value = "";
    $("inpPhotoStudioFiles").value = "";
    $("inpPhotoCameraFile").value = "";
    $("inpDeckTitle").value = "";
    $("inpDeckGroup").value = "";
    $("inpDeckSubject").value = "";
    renderQuickCourseChips("upGroupQuickChips", "inpDeckGroup");
    $("dropZoneLabel").textContent = ".docx, .pdf yoki .txt faylni tanlang (yoki shu yerga tashlang)";
    $("pdfScanPromptBox").classList.add("hidden");
    $("upErr1").classList.add("hidden");
    $("upPhotoErr").classList.add("hidden");
    $("photoDraftsStatus").classList.add("hidden");
    $("uploadSourceTabs").classList.remove("hidden");
    renderPhotoDraftsList();
    setUploadSourceTab(initialTab);
    $("modalUpload").classList.remove("hidden");
  }

  function handleFileChosen(file) {
    if (!file) return;
    const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
    pendingUploadFile = { name: file.name, file };
    pendingScannedPdf = null;
    $("pdfScanPromptBox").classList.add("hidden");
    $("upErr1").classList.add("hidden");
    $("dropZoneLabel").textContent = `✓ Tanlandi: ${file.name} (${sizeMb} MB)`;
    if (!$("inpDeckTitle").value) {
      $("inpDeckTitle").value = file.name.replace(/\.(docx?|pdf|txt)$/i, "");
    }
  }

  async function addPhotoFilesToStudio(fileList) {
    const files = Array.from(fileList || []).slice(0, 20);
    if (!files.length) return;
    $("upPhotoErr").classList.add("hidden");
    const st = $("photoDraftsStatus");
    st.classList.remove("hidden");

    for (let i = 0; i < files.length; i++) {
      const f = files[i];
      st.textContent = `⏳ Rasm tayyorlanmoqda (${i + 1}/${files.length}): ${f.name}...`;
      try {
        const dataUrl = await compressImageFile(f, 1200, 0.82);
        const cleanName = (f.name || "").replace(/\.[a-z0-9]+$/i, "").replace(/[_-]+/g, " ").trim();
        const guessAns = (cleanName && !/^(img|image|photo|dsc|screenshot|screen|rasm|whatsapp)/i.test(cleanName))
          ? cleanName
          : "";
        photoDrafts.push({
          id: "pd_" + Date.now() + "_" + Math.random().toString(36).slice(2, 6),
          dataUrl,
          mediaUrl: "",
          q: "Rasmda nima tasvirlangan?",
          cText: guessAns,
          wText: "",
          x: null,
          aiDone: false,
        });
      } catch (e) {}
    }

    st.textContent = `✓ ${photoDrafts.length} ta rasm tayyor! Javob nomini yozing yoki '✨ AI bilan to'ldirish' tugmasini bosing.`;
    renderPhotoDraftsList();
  }

  function syncPhotoDraftInputsFromDOM() {
    $("photoDraftsList").querySelectorAll("[data-pd-id]").forEach(row => {
      const id = row.getAttribute("data-pd-id");
      const d = photoDrafts.find(x => x.id === id);
      if (!d) return;
      const qInp = row.querySelector("[data-pd-q]");
      const cInp = row.querySelector("[data-pd-c]");
      const wInp = row.querySelector("[data-pd-w]");
      if (qInp) d.q = qInp.value;
      if (cInp) d.cText = cInp.value;
      if (wInp) d.wText = wInp.value;
    });
  }

  function renderPhotoDraftsList() {
    const box = $("photoDraftsList");
    if (!photoDrafts.length) {
      box.innerHTML = `<div style="text-align:center; color:var(--muted); font-size:12.5px; padding:16px; border:1px dashed var(--border); border-radius:12px">
        Hali rasm tanlanmadi. Tepadan galereya yoki kamerani bosing (yoki skrinshotni Paste / Ctrl+V qiling).
      </div>`;
      return;
    }

    box.innerHTML = photoDrafts.map((d, idx) => `
      <div class="visual-draft-card" data-pd-id="${d.id}">
        <div style="display:flex; flex-direction:column; gap:5px; align-items:center">
          <img src="${esc(d.mediaUrl || d.dataUrl)}" class="visual-draft-thumb" alt="Draft" />
          <span class="badge ${d.aiDone ? "badge-green" : "badge-muted"}">${d.aiDone ? "✨ AI tayyor" : `#${idx + 1}`}</span>
          <button class="btn btn-outline btn-sm" style="width:100%; padding:3px 6px; font-size:11px" data-pd-clone="${d.id}" title="Shu 1 ta rasmga yana boshqa savol bog'lash (0 MB)">➕ Savol</button>
          <button class="btn btn-outline btn-sm" style="width:100%; padding:3px 6px; font-size:11px" data-pd-zoom="${d.id}">🔍 Zoom</button>
          <button class="btn btn-danger btn-sm" style="width:100%; padding:3px 6px" data-pd-del="${d.id}">✕</button>
        </div>
        <div style="display:flex; flex-direction:column; gap:7px; min-width:0">
          <input class="input" data-pd-q value="${esc(d.q)}" placeholder="Savol (masalan: Rasmda nima ko'rsatilgan?)" />
          <input class="input" style="border-color:rgba(16,185,129,0.55)" data-pd-c value="${esc(d.cText)}" placeholder="✓ To'g'ri javob / Rasm nomi (majburiy)" />
          <textarea class="textarea" rows="2" data-pd-w placeholder="− Noto'g'ri variantlar (har qatorda 1 tadan; bo'sh qoldirsangiz boshqa rasmlar javobidan avto-olinadi!)">${esc(d.wText)}</textarea>
        </div>
      </div>
    `).join("");

    box.querySelectorAll("[data-pd-clone]").forEach(btn => {
      btn.addEventListener("click", () => {
        syncPhotoDraftInputsFromDOM();
        const id = btn.getAttribute("data-pd-clone");
        const idx = photoDrafts.findIndex(x => x.id === id);
        if (idx === -1) return;
        const srcDraft = photoDrafts[idx];
        photoDrafts.splice(idx + 1, 0, {
          id: "pd_" + Date.now() + "_" + Math.random().toString(36).slice(2, 6),
          dataUrl: srcDraft.dataUrl,
          mediaUrl: srcDraft.mediaUrl,
          q: "Shu rasmda yana qaysi qism / belgi so'ralgan?",
          cText: "",
          wText: "",
          x: null,
          aiDone: false,
        });
        showToast("➕ Shu rasmning o'ziga yangi savol bog'landi (qayta yuklanmaydi, 0 MB!)");
        renderPhotoDraftsList();
      });
    });

    box.querySelectorAll("[data-pd-del]").forEach(btn => {
      btn.addEventListener("click", () => {
        syncPhotoDraftInputsFromDOM();
        const id = btn.getAttribute("data-pd-del");
        photoDrafts = photoDrafts.filter(x => x.id !== id);
        renderPhotoDraftsList();
      });
    });
    box.querySelectorAll("[data-pd-zoom]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-pd-zoom");
        const found = photoDrafts.find(x => x.id === id);
        if (found) openImageZoom(found.mediaUrl || found.dataUrl, "Rasm");
      });
    });
  }

  async function runAiVisionOnPhotoDrafts() {
    syncPhotoDraftInputsFromDOM();
    if (!photoDrafts.length) {
      showToast("📸 Avval kamida 1 ta rasm yoki skrinshot tanlang!");
      return;
    }

    const btn = $("btnRunAiOnDrafts");
    const st = $("photoDraftsStatus");
    const mode = $("selVisionMode").value;
    btn.disabled = true;
    btn.textContent = "⏳ AI tahlil qilmoqda...";
    st.classList.remove("hidden");

    const updatedList = [];
    for (let i = 0; i < photoDrafts.length; i++) {
      const d = photoDrafts[i];
      if (d.aiDone && d.cText.trim()) {
        updatedList.push(d);
        continue;
      }
      st.textContent = `🤖 AI Vision rasmni o'qimoqda (${i + 1} / ${photoDrafts.length})...`;
      const { data } = await api("/api/baza/vision-parse", {
        method: "POST",
        body: JSON.stringify({
          data_url: d.dataUrl,
          mode,
          hint: d.cText.trim(),
        }),
      });

      if (data.ok && Array.isArray(data.cards) && data.cards.length > 0) {
        data.cards.forEach((cObj, cIdx) => {
          updatedList.push({
            id: cIdx === 0 ? d.id : d.id + "_" + cIdx,
            dataUrl: d.dataUrl,
            mediaUrl: cObj.img || (data.media ? data.media.url : ""),
            attachImg: Boolean(cObj.img),
            q: cObj.q || "Rasmda nima tasvirlangan?",
            cText: (cObj.c || []).join(" | "),
            wText: (cObj.w || []).join("\n"),
            x: cObj.x || null,
            aiDone: Boolean(data.ai_used),
          });
        });
      } else {
        if (data.media && data.media.url) d.mediaUrl = data.media.url;
        updatedList.push(d);
        if (data.error) showToast(data.error);
      }
    }

    photoDrafts = updatedList;
    renderPhotoDraftsList();
    st.textContent = `✅ AI tahlili yakunlandi! Jami ${photoDrafts.length} ta tayyor savol. Tekshirib 'Davom etish' ni bosing.`;
    btn.disabled = false;
    btn.textContent = "✨ Tanlangan rasmlarni AI bilan to'ldirish";
  }

  async function finalizePhotoStudioToStep2() {
    syncPhotoDraftInputsFromDOM();
    const errEl = $("upPhotoErr");
    errEl.classList.add("hidden");

    if (!photoDrafts.length) {
      errEl.textContent = "Iltimos, kamida 1 ta rasm tanlang.";
      errEl.classList.remove("hidden");
      return;
    }

    const missingAns = photoDrafts.some(d => !d.cText.trim());
    if (missingAns) {
      errEl.textContent = "Har bir rasm uchun '✓ To'g'ri javob' qatorini to'ldiring (yoki '✨ AI bilan to'ldirish' tugmasini bosing).";
      errEl.classList.remove("hidden");
      return;
    }

    const btn = $("btnContinuePhotoDeck");
    btn.disabled = true;
    btn.textContent = "⏳ Rasmlar serverga saqlanmoqda...";

    // Collect pool of all correct answers for smart sibling distractor auto-generation!
    const allCorrectPool = [];
    photoDrafts.forEach(d => {
      d.cText.split(/\n|\|/).map(s => s.trim()).filter(Boolean).forEach(ans => {
        if (!allCorrectPool.includes(ans)) allCorrectPool.push(ans);
      });
    });

    const finalCards = [];
    const uploadedByDataUrl = new Map();
    for (let i = 0; i < photoDrafts.length; i++) {
      const d = photoDrafts[i];
      if (!d.mediaUrl && d.dataUrl) {
        if (uploadedByDataUrl.has(d.dataUrl)) {
          d.mediaUrl = uploadedByDataUrl.get(d.dataUrl);
        } else {
          const { data: upRes } = await api("/api/media/upload", {
            method: "POST",
            body: JSON.stringify({ data_url: d.dataUrl }),
          });
          if (!upRes.ok || !upRes.media) {
            btn.disabled = false;
            btn.textContent = "Davom etish (Bazani nomlash va saqlash) →";
            errEl.textContent = upRes.error || "Rasm yuklashda xatolik yuz berdi.";
            errEl.classList.remove("hidden");
            return;
          }
          d.mediaUrl = upRes.media.url;
          uploadedByDataUrl.set(d.dataUrl, d.mediaUrl);
        }
      }

      const cList = d.cText.split(/\n|\|/).map(s => s.trim()).filter(Boolean);
      let wList = d.wText.split(/\n/).map(s => s.trim()).filter(Boolean);

      if (wList.length === 0) {
        const candidates = shuffle(allCorrectPool.filter(a => !cList.includes(a)));
        wList = candidates.slice(0, 3);
        const fallbacks = ["Yuqoridagilarning barchasi", "To'g'ri javob berilmagan", "Norma holati"];
        let fIdx = 0;
        while (wList.length < 3 && fIdx < fallbacks.length) {
          if (!cList.includes(fallbacks[fIdx]) && !wList.includes(fallbacks[fIdx])) {
            wList.push(fallbacks[fIdx]);
          }
          fIdx++;
        }
      }

      const shouldAttach = d.attachImg !== undefined ? d.attachImg : true;
      finalCards.push({
        q: d.q.trim() || "Rasmda nima tasvirlangan?",
        c: cList,
        w: wList,
        img: shouldAttach ? d.mediaUrl : "",
        x: d.x || null,
      });
    }

    btn.disabled = false;
    btn.textContent = "Davom etish (Bazani nomlash va saqlash) →";

    previewFormatName = `Rasmli Test (${finalCards.length} ta)`;
    previewTopicsPayload = [{ title: "1-mavzu: Rasmli testlar", cards: finalCards }];

    showUploadStep2Summary({
      format: previewFormatName,
      total: finalCards.length,
      multi: finalCards.filter(c => c.c.length > 1).length,
      images: finalCards.filter(c => c.img).length,
      uniqueImages: new Set(finalCards.map(c => c.img).filter(Boolean)).size,
    });
  }

  let _pdfJsLoadingPromise = null;
  function ensurePdfJsLoaded() {
    if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
    if (_pdfJsLoadingPromise) return _pdfJsLoadingPromise;
    _pdfJsLoadingPromise = new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js";
      s.async = true;
      s.onload = () => {
        if (window.pdfjsLib) {
          window.pdfjsLib.GlobalWorkerOptions.workerSrc =
            "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
          resolve(window.pdfjsLib);
        } else {
          reject(new Error("PDF.js yuklanmadi"));
        }
      };
      s.onerror = () => reject(new Error("PDF.js CDN yuklanmadi"));
      document.head.appendChild(s);
    });
    return _pdfJsLoadingPromise;
  }

  async function extractPdfStructuredInBrowser(file, btn) {
    let pdfjsLib;
    try {
      btn.textContent = "⏳ PDF o'qish moduli yuklanmoqda...";
      pdfjsLib = await ensurePdfJsLoaded();
    } catch (cdnErr) {
      // Fallback to server-side pypdf if CDN unreachable and file < 3.1 MB
      if (file.size < 3.1 * 1024 * 1024) {
        const b64 = await new Promise((resolve, reject) => {
          const r = new FileReader();
          r.onerror = () => reject(new Error("PDF faylni o'qishda xatolik"));
          r.onload = () => resolve(r.result);
          r.readAsDataURL(file);
        });
        return { filename: file.name, content_base64: b64 };
      }
      throw new Error("Katta PDF o'qish uchun internet aloqasi kerak (PDF.js yuklanmadi).");
    }

    const buf = await file.arrayBuffer();
    const pdfDoc = await pdfjsLib.getDocument({ data: new Uint8Array(buf) }).promise;
    const totalPages = pdfDoc.numPages;
    const allLines = [];
    let totalChars = 0;

    // Track embedded images on text pages (for diagrams inside PDF test banks)
    const opsRef = pdfjsLib.OPS || {};
    const imgOpCodes = new Set(
      [opsRef.paintImageXObject, opsRef.paintJpegXObject, opsRef.paintInlineImageXObject].filter(Boolean)
    );
    const seenHashCounts = new Map();
    const pageImgUrls = new Map(); // pageNum -> [url]

    for (let pNum = 1; pNum <= totalPages; pNum++) {
      btn.textContent = `⏳ PDF o'qilmoqda: ${pNum} / ${totalPages} sahifa...`;
      const page = await pdfDoc.getPage(pNum);
      const tc = await page.getTextContent();
      const rawItems = tc.items || [];

      // Group text fragments into reading-order lines by Y coordinate
      const lineBuckets = [];
      for (const it of rawItems) {
        const txt = String(it.str || "");
        if (!txt) continue;
        const x = (it.transform && it.transform[4]) || 0;
        const y = (it.transform && it.transform[5]) || 0;
        const w = it.width || 0;
        let isBold = /bold|black|heavy|semibold|demi/i.test(String(it.fontName || ""));
        if (!isBold && it.fontName && page.commonObjs && typeof page.commonObjs.has === "function" && page.commonObjs.has(it.fontName)) {
          try {
            const fObj = page.commonObjs.get(it.fontName);
            if (fObj && /bold|black|heavy|semibold|demi/i.test(String(fObj.name || ""))) {
              isBold = true;
            }
          } catch (e) {}
        }

        let bucket = null;
        for (let bi = lineBuckets.length - 1; bi >= Math.max(0, lineBuckets.length - 5); bi--) {
          if (Math.abs(lineBuckets[bi].y - y) <= 2.6) {
            bucket = lineBuckets[bi];
            break;
          }
        }
        if (!bucket) {
          bucket = { y, chunks: [] };
          lineBuckets.push(bucket);
        }
        bucket.chunks.push({ x, w, txt, isBold });
      }

      lineBuckets.sort((a, b) => b.y - a.y);
      let pageChars = 0;
      const pageLines = [];

      for (const b of lineBuckets) {
        b.chunks.sort((a, c) => a.x - c.x);
        let lineStr = "";
        let totalCh = 0;
        let boldCh = 0;
        let prevEnd = null;
        for (const ch of b.chunks) {
          if (prevEnd !== null && ch.x - prevEnd > 2.2 && !lineStr.endsWith(" ") && !ch.txt.startsWith(" ")) {
            lineStr += " ";
          }
          lineStr += ch.txt;
          const cleanLen = ch.txt.trim().length;
          totalCh += cleanLen;
          if (ch.isBold) boldCh += cleanLen;
          prevEnd = ch.x + ch.w;
        }
        const trimmed = lineStr.replace(/\s+/g, " ").trim();
        if (!trimmed) continue;
        pageChars += trimmed.length;
        totalChars += trimmed.length;
        pageLines.push({
          text: trimmed,
          bold: totalCh > 0 ? (boldCh / totalCh >= 0.6) : false,
        });
      }

      // Check for meaningful diagram images on text-bearing PDF pages (skip huge textbooks > 120 pages for speed)
      if (pageChars >= 40 && totalPages <= 120 && imgOpCodes.size > 0) {
        try {
          const opList = await page.getOperatorList();
          const imgNames = [];
          for (let oi = 0; oi < opList.fnArray.length; oi++) {
            if (imgOpCodes.has(opList.fnArray[oi])) {
              const args = opList.argsArray[oi];
              const nm = args && args[0];
              if (typeof nm === "string" && !imgNames.includes(nm)) imgNames.push(nm);
            }
          }
          if (imgNames.length > 0 && imgNames.length <= 6) {
            for (const nm of imgNames) {
              if (!page.objs || !page.objs.has(nm)) continue;
              const imgObj = page.objs.get(nm);
              if (!imgObj || !imgObj.width || !imgObj.height) continue;
              if (imgObj.width < 95 || imgObj.height < 95) continue;
              if (imgObj.width / imgObj.height > 7 || imgObj.height / imgObj.width > 7) continue;

              const cnv = document.createElement("canvas");
              const scale = Math.min(1, 1100 / Math.max(imgObj.width, imgObj.height));
              cnv.width = Math.max(1, Math.round(imgObj.width * scale));
              cnv.height = Math.max(1, Math.round(imgObj.height * scale));
              const ctx = cnv.getContext("2d");
              if (imgObj.bitmap) {
                ctx.drawImage(imgObj.bitmap, 0, 0, cnv.width, cnv.height);
              } else if (imgObj.data) {
                const tmpC = document.createElement("canvas");
                tmpC.width = imgObj.width;
                tmpC.height = imgObj.height;
                const tmpCtx = tmpC.getContext("2d");
                const imgData = tmpCtx.createImageData(imgObj.width, imgObj.height);
                const src = imgObj.data;
                if (src.length === imgObj.width * imgObj.height * 4) {
                  imgData.data.set(src);
                } else if (src.length === imgObj.width * imgObj.height * 3) {
                  for (let s = 0, d = 0; s < src.length; s += 3, d += 4) {
                    imgData.data[d] = src[s];
                    imgData.data[d + 1] = src[s + 1];
                    imgData.data[d + 2] = src[s + 2];
                    imgData.data[d + 3] = 255;
                  }
                } else {
                  continue;
                }
                tmpCtx.putImageData(imgData, 0, 0);
                ctx.drawImage(tmpC, 0, 0, cnv.width, cnv.height);
              } else {
                continue;
              }
              const durl = cnv.toDataURL("image/jpeg", 0.8);
              const sig = durl.slice(0, 120) + "_" + durl.length;
              const seenCnt = (seenHashCounts.get(sig) || 0) + 1;
              seenHashCounts.set(sig, seenCnt);
              if (seenCnt > 5) continue; // skip repeated header/watermark logos

              if (!pageImgUrls.has(sig)) {
                const { data: upRes } = await api("/api/media/upload", {
                  method: "POST",
                  body: JSON.stringify({ data_url: durl }),
                });
                if (upRes.ok && upRes.media) pageImgUrls.set(sig, upRes.media.url);
              }
              const mediaUrl = pageImgUrls.get(sig);
              if (mediaUrl) {
                pageLines.unshift({ text: `[img:${mediaUrl}]`, bold: false, image_only: true });
              }
            }
          }
        } catch (imgErr) {}
      }

      for (const pl of pageLines) {
        allLines.push(pl);
      }
    }

    // If scanned / image-only PDF (like Kardiovaskular sistema.pdf), offer instant Page-to-Image Photo Studio import!
    if (totalChars < 80) {
      pendingScannedPdf = { pdfDoc, numPages: totalPages, name: file.name };
      $("inpPdfFrom").value = "1";
      $("inpPdfFrom").max = String(totalPages);
      $("inpPdfTo").value = String(Math.min(15, totalPages));
      $("inpPdfTo").max = String(totalPages);
      $("pdfScanInfoText").innerHTML =
        `📸 <b>Bu skanerlangan (rasmli) PDF ekan (${totalPages} sahifa)!</b><br>` +
        `Matn qatlami yo'q — sahifalarni rasmga aylantirib <b>📸 Rasmli Test / AI Vision</b> studiyasiga o'tkazishimiz mumkin (bir martada 15–20 sahifagacha tavsiya):`;
      $("pdfScanPromptBox").classList.remove("hidden");
      return null;
    }

    btn.textContent = "⏳ Savollar va mavzular ajratilmoqda...";
    const jsonStr = JSON.stringify(allLines);
    const gz = await gzipStringToBase64(jsonStr);
    if (gz) {
      return { filename: file.name, pdf_lines_gz_b64: gz };
    }
    return { filename: file.name, pdf_lines: allLines };
  }

  async function importScannedPdfPagesToPhotoStudio() {
    if (!pendingScannedPdf) return;
    const { pdfDoc, numPages, name } = pendingScannedPdf;
    const fromP = Math.max(1, Math.min(numPages, Number($("inpPdfFrom").value || 1)));
    const toP = Math.max(fromP, Math.min(numPages, Number($("inpPdfTo").value || fromP)));
    if (toP - fromP + 1 > 20) {
      showToast("Telefon qotib qolmasligi uchun bir martada ko'pi bilan 20 ta sahifani tanlang.");
      return;
    }

    const btn = $("btnConvertScannedPdf");
    btn.disabled = true;
    photoDrafts = [];

    for (let p = fromP; p <= toP; p++) {
      btn.textContent = `⏳ Sahifa rasmga o'tkazilmoqda: ${p} / ${toP}...`;
      const page = await pdfDoc.getPage(p);
      const vp0 = page.getViewport({ scale: 1 });
      const targetScale = Math.min(1.8, 1250 / Math.max(vp0.width, vp0.height));
      const vp = page.getViewport({ scale: Math.max(1.0, targetScale) });

      const cnv = document.createElement("canvas");
      cnv.width = Math.round(vp.width);
      cnv.height = Math.round(vp.height);
      const ctx = cnv.getContext("2d");
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, cnv.width, cnv.height);
      await page.render({ canvasContext: ctx, viewport: vp }).promise;

      const dataUrl = cnv.toDataURL("image/jpeg", 0.82);
      photoDrafts.push({
        id: "pd_pdf_" + p + "_" + Date.now(),
        dataUrl,
        mediaUrl: "",
        q: `${name.replace(/\.pdf$/i, "")} — ${p}-sahifa bo'yicha savol:`,
        cText: "",
        wText: "",
        x: null,
        aiDone: false,
      });
    }

    btn.disabled = false;
    btn.textContent = "📸 Sahifalarni rasmga o'tkazish →";
    $("pdfScanPromptBox").classList.add("hidden");
    setUploadSourceTab("photo");
    renderPhotoDraftsList();
    const st = $("photoDraftsStatus");
    st.classList.remove("hidden");
    st.textContent = `✓ ${photoDrafts.length} ta PDF sahifasi rasmga o'tkazildi! '✨ Tanlangan rasmlarni AI bilan to'ldirish' tugmasini bosing.`;
    showToast(`📸 ${photoDrafts.length} ta PDF sahifasi Rasmli Studiyaga o'tkazildi!`);
  }

  async function buildPreviewPayloadForFile(fileObj, btn) {
    const fname = fileObj.name || "baza.txt";
    const f = fileObj.file;
    const isDocx = /\.docx$/i.test(fname);
    const isPdf = /\.pdf$/i.test(fname);
    const isOldDoc = /\.doc$/i.test(fname);

    if (isOldDoc) {
      throw new Error("Eski Word (.doc) format aniqlandi! Word dasturida 'Сохранить как -> Документ Word (.docx)' qilib saqlab yuklang.");
    }

    if (isPdf) {
      return await extractPdfStructuredInBrowser(f, btn);
    }

    if (!isDocx) {
      const b64 = await new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onerror = () => reject(new Error("Faylni o'qishda xatolik"));
        r.onload = () => resolve(r.result);
        r.readAsDataURL(f);
      });
      return { filename: fname, content_base64: b64 };
    }

    // Client-side .docx ZIP unpack + deduplicated media upload (works for 20MB–100MB .docx on Vercel!)
    btn.textContent = "⏳ Word (.docx) fayl ochilmoqda...";
    let zip;
    try {
      zip = await unpackDocxZipEntries(f);
    } catch (zErr) {
      if (zErr && zErr.message === "NO_DECOMPRESSION_STREAM" && f.size < 3.1 * 1024 * 1024) {
        const b64 = await new Promise((resolve, reject) => {
          const r = new FileReader();
          r.onerror = () => reject(new Error("Faylni o'qishda xatolik"));
          r.onload = () => resolve(r.result);
          r.readAsDataURL(f);
        });
        return { filename: fname, content_base64: b64 };
      }
      throw zErr;
    }

    const docXmlBytes = await zip.readEntryBytes("word/document.xml");
    if (!docXmlBytes) {
      throw new Error("Word (.docx) ichidan matn topilmadi (word/document.xml yo'q).");
    }
    const decoder = new TextDecoder("utf-8");
    const docXmlStr = decoder.decode(docXmlBytes);

    const relsBytes = await zip.readEntryBytes("word/_rels/document.xml.rels");
    const relsXmlStr = relsBytes ? decoder.decode(relsBytes) : "";

    // Find only image files in word/media/* actually referenced by document.xml.rels
    const referencedMediaPaths = [];
    if (relsXmlStr) {
      const relRegex = /<Relationship\b[^>]*>/gi;
      let m;
      while ((m = relRegex.exec(relsXmlStr)) !== null) {
        const tag = m[0];
        const typeM = /\bType="([^"]+)"/i.exec(tag);
        const targetM = /\bTarget="([^"]+)"/i.exec(tag);
        const idM = /\bId="([^"]+)"/i.exec(tag);
        if (!typeM || !targetM || !idM) continue;
        if (!typeM[1].toLowerCase().includes("image")) continue;
        if (!docXmlStr.includes(`"${idM[1]}"`)) continue;
        const normPath = normalizeDocxRelPath(targetM[1]);
        if (normPath && zip.entries.has(normPath) && !referencedMediaPaths.includes(normPath)) {
          referencedMediaPaths.push(normPath);
        }
      }
    }

    const mediaMap = {};
    if (referencedMediaPaths.length > 0) {
      // Deduplicate identical images by content hash before uploading!
      const uniqueJobs = []; // [{ hash, paths: [], bytes, ext }]
      const byHash = new Map();

      for (const mPath of referencedMediaPaths) {
        const ext = (mPath.split(".").pop() || "").toLowerCase();
        if (ext === "wmf") continue;
        const imgBytes = await zip.readEntryBytes(mPath);
        if (!imgBytes || imgBytes.length < 320) continue;
        const h = await hashBytesHex(imgBytes);
        if (byHash.has(h)) {
          byHash.get(h).paths.push(mPath);
        } else {
          const job = { hash: h, paths: [mPath], bytes: imgBytes, ext };
          byHash.set(h, job);
          uniqueJobs.push(job);
        }
      }

      let doneCount = 0;
      const totalUnique = uniqueJobs.length;
      const CONCURRENCY = 4;
      let cursor = 0;

      async function worker() {
        while (cursor < uniqueJobs.length) {
          const job = uniqueJobs[cursor++];
          btn.textContent = `⏳ Noyob rasmlar yuklanmoqda: ${doneCount + 1} / ${totalUnique}...`;

          let dataUrlToSend = "";
          if (job.ext === "emf") {
            dataUrlToSend = "data:image/x-emf;base64," + uint8ToBase64(job.bytes);
          } else {
            const mimeMap = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", bmp: "image/bmp" };
            const mime = mimeMap[job.ext] || "image/png";
            const imgFile = new File([job.bytes], `img.${job.ext}`, { type: mime });
            dataUrlToSend = await compressImageFile(imgFile, 1200, 0.82);
          }

          const { data: upRes } = await api("/api/media/upload", {
            method: "POST",
            body: JSON.stringify({ data_url: dataUrlToSend }),
          });
          if (upRes.ok && upRes.media && upRes.media.url) {
            for (const p of job.paths) {
              mediaMap[p] = upRes.media.url;
            }
          }
          doneCount++;
          btn.textContent = `⏳ Noyob rasmlar yuklandi: ${doneCount} / ${totalUnique}...`;
        }
      }

      const workers = [];
      for (let w = 0; w < Math.min(CONCURRENCY, uniqueJobs.length); w++) {
        workers.push(worker());
      }
      await Promise.all(workers);
    }

    btn.textContent = "⏳ Savollar va mavzular ajratilmoqda...";
    const gzXml = await gzipStringToBase64(docXmlStr);
    if (gzXml) {
      return {
        filename: fname,
        document_xml_gz_b64: gzXml,
        rels_xml: relsXmlStr,
        media_map: mediaMap,
      };
    }
    return {
      filename: fname,
      document_xml: docXmlStr,
      rels_xml: relsXmlStr,
      media_map: mediaMap,
    };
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

    let reqPayload;
    try {
      if (pendingUploadFile) {
        const filePart = await buildPreviewPayloadForFile(pendingUploadFile, btn);
        if (!filePart) {
          // Scanned PDF prompt shown cleanly inside modal
          btn.disabled = false;
          btn.textContent = "🔍 Tahlil qilish va Mavzularga ajratish →";
          return;
        }
        reqPayload = Object.assign({}, filePart, {
          topic_mode: $("selTopicMode").value,
          chunk_size: 30,
          assume_first: $("chkAssumeFirst").checked,
          allow_open_questions: $("chkAllowOpen").checked,
        });
      } else {
        reqPayload = {
          filename: "matn_baza.txt",
          raw_text: rawText,
          topic_mode: $("selTopicMode").value,
          chunk_size: 30,
          assume_first: $("chkAssumeFirst").checked,
          allow_open_questions: $("chkAllowOpen").checked,
        };
      }
    } catch (prepErr) {
      btn.disabled = false;
      btn.textContent = "🔍 Tahlil qilish va Mavzularga ajratish →";
      $("upErr1").textContent = prepErr.message || "Faylni tayyorlashda xatolik.";
      $("upErr1").classList.remove("hidden");
      return;
    }

    const { data } = await api("/api/baza/preview", {
      method: "POST",
      body: JSON.stringify(reqPayload),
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

    showUploadStep2Summary({
      format: data.format,
      total: data.stats.total,
      multi: data.stats.multi_answer,
      images: data.stats.with_images || 0,
      uniqueImages: data.stats.unique_images || 0,
      openQa: data.stats.open_qa || 0,
    });
  }

  function showUploadStep2Summary({ format, total, multi, images, uniqueImages, openQa }) {
    let imgChip = "";
    if (images > 0) {
      const dedupNote = (uniqueImages && uniqueImages < images)
        ? ` — atigi ${uniqueImages} ta noyob rasm saqlandi, xotira tejaldi!`
        : "";
      imgChip = ` · <b style="color:var(--sky)">🖼 ${images} tasi rasmli${dedupNote}</b>`;
    }
    const openChip = openQa > 0
      ? ` · <b style="color:var(--amber)">📖 ${openQa} ta og'zaki savol (Anki + AI javob)</b>`
      : ` (<b>${multi} tasi</b> ko'p javobli)`;
    $("upPreviewSummary").innerHTML = `
      <b>✓ Muvaffaqiyatli tayyorlandi!</b> Format: <b>${esc(format)}</b> ·
      Jami <b>${total} ta</b> savol${openChip}${imgChip} ·
      <b>${previewTopicsPayload.length} ta</b> mavzuga ajratildi.
    `;

    const isAppend = appendTargetDeckId > 0;
    $("upStep2MetaFields").classList.toggle("hidden", isAppend);
    $("upGroupQuickChips").classList.toggle("hidden", isAppend);
    if (!isAppend && !$("inpDeckTitle").value) {
      $("inpDeckTitle").value = pendingUploadFile
        ? pendingUploadFile.name.replace(/\.(docx?|pdf|txt)$/i, "")
        : (images > 0 ? "Rasmli test bazam" : "Mening yangi bazam");
    }
    $("admPublicToggleWrap").classList.toggle("hidden", isAppend || !(currentUser && currentUser.is_admin));
    if (!isAppend) renderQuickCourseChips("upGroupQuickChips", "inpDeckGroup");

    $("upTopicsPreviewList").innerHTML = previewTopicsPayload.map((t, idx) => {
      const imgCnt = (t.cards || []).filter(c => cardHasAnyImage(c)).length;
      return `
        <div style="display:flex; align-items:center; gap:8px">
          <input class="input up-topic-inp" data-tidx="${idx}" value="${esc(t.title)}" />
          <span class="badge badge-muted" style="flex-shrink:0">${t.cards.length} savol${imgCnt ? ` · 🖼${imgCnt}` : ""}</span>
        </div>
      `;
    }).join("");

    $("uploadSourceTabs").classList.add("hidden");
    $("upStep1").classList.add("hidden");
    $("upPhotoStep").classList.add("hidden");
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

    if (appendTargetDeckId > 0) {
      const targetId = appendTargetDeckId;
      const { data } = await api(`/api/decks/${targetId}/append`, {
        method: "POST",
        body: JSON.stringify({ topics: previewTopicsPayload }),
      });
      btn.disabled = false;
      btn.textContent = "✓ Saqlash va Yodlashni boshlash";
      if (!data.ok) {
        showToast(data.error || "Qo'shishda xatolik");
        return;
      }
      appendTargetDeckId = 0;
      $("modalUpload").classList.add("hidden");
      showToast(`🎉 Bazaga ${data.added_cards} ta savol qo'shildi!`);
      await loadLibraryDecks();
      openDeck(targetId);
      return;
    }

    const { data } = await api("/api/baza/save", {
      method: "POST",
      body: JSON.stringify({
        title: $("inpDeckTitle").value.trim() || "Mening bazam",
        group_name: $("inpDeckGroup").value.trim(),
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
    showToast("🎉 Baza saqlandi! Yodlashni boshlaymiz.");
    await loadLibraryDecks();
    openDeck(data.deck.id);
  }

  // ------------------------------------------------------------------
  // Edit Deck / Manba & Topics Manager (#modalDeckEdit)
  // ------------------------------------------------------------------
  async function openDeckEditModal(deckId) {
    if (!currentUser) {
      openAuthModal(false);
      return;
    }
    const { data } = await api(`/api/decks/${deckId}`);
    if (!data.ok || !data.deck) {
      showToast(data.error || "Bazani ochib bo'lmadi.");
      return;
    }
    if (!data.deck.can_edit) {
      showToast("Bu bazani faqat muallif yoki Admin tahrirlay oladi.");
      return;
    }

    editingDeckData = { deck: data.deck, topics: data.topics || [] };
    $("deckEditModalHeading").textContent = `✎ Tahrirlash: ${data.deck.title}`;
    $("inpEditDeckTitle").value = data.deck.title || "";
    $("inpEditDeckGroup").value = data.deck.group_name || "";
    $("inpEditDeckSubject").value = data.deck.subject || "";
    $("inpEditDeckDesc").value = data.deck.description || "";
    $("editDeckPublicWrap").classList.toggle("hidden", !(currentUser && currentUser.is_admin));
    $("chkEditDeckPublic").checked = Boolean(data.deck.is_public);
    renderQuickCourseChips("editDeckGroupChips", "inpEditDeckGroup");
    renderEditDeckTopicsList();
    $("modalDeckEdit").classList.remove("hidden");
  }

  function renderEditDeckTopicsList() {
    if (!editingDeckData) return;
    const topics = editingDeckData.topics || [];
    $("editDeckTopicsCount").textContent = `${topics.length} ta`;
    const listEl = $("editDeckTopicsList");
    if (!topics.length) {
      listEl.innerHTML = `<div style="font-size:12.5px; color:var(--muted); padding:10px">Mavzular qolmadi.</div>`;
      return;
    }
    listEl.innerHTML = topics.map(t => `
      <div style="display:flex; align-items:center; gap:6px" data-et-row="${t.id}">
        <input class="input" data-et-inp="${t.id}" value="${esc(t.title)}" style="flex:1; padding:7px 10px" />
        <span class="badge badge-muted" style="flex-shrink:0">${t.card_count || 0}</span>
        <button class="btn btn-primary btn-sm" data-et-save="${t.id}" title="Mavzu nomini saqlash">💾</button>
        <button class="btn btn-danger btn-sm" data-et-del="${t.id}" title="Mavzuni va uning savollarini o'chirish">🗑</button>
      </div>
    `).join("");

    listEl.querySelectorAll("[data-et-save]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const tid = Number(btn.getAttribute("data-et-save"));
        const inp = listEl.querySelector(`[data-et-inp="${tid}"]`);
        const nextTitle = inp ? inp.value.trim() : "";
        if (!nextTitle) return;
        const { data } = await api(`/api/topics/${tid}`, {
          method: "PATCH",
          body: JSON.stringify({ title: nextTitle }),
        });
        if (data.ok) {
          const tObj = editingDeckData.topics.find(x => x.id === tid);
          if (tObj) tObj.title = nextTitle;
          if (activeDeckData && activeDeckData.deck.id === editingDeckData.deck.id) {
            const at = activeDeckData.topics.find(x => x.id === tid);
            if (at) at.title = nextTitle;
            renderTopicsSidebar();
          }
          showToast("✓ Mavzu nomi saqlandi!");
        }
      });
    });

    listEl.querySelectorAll("[data-et-del]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const tid = Number(btn.getAttribute("data-et-del"));
        const tObj = editingDeckData.topics.find(x => x.id === tid);
        const cnt = tObj ? (tObj.card_count || 0) : 0;
        const yes = await uiConfirm(`"${tObj ? tObj.title : "Mavzu"}" bo'limi va uning ${cnt} ta savoli o'chirilsinmi?`, "Mavzuni o'chirish");
        if (!yes) return;
        const { data } = await api(`/api/topics/${tid}`, { method: "DELETE" });
        if (data.ok) {
          editingDeckData.topics = editingDeckData.topics.filter(x => x.id !== tid);
          renderEditDeckTopicsList();
          await loadLibraryDecks();
          if (activeDeckData && activeDeckData.deck.id === editingDeckData.deck.id) {
            await openDeck(editingDeckData.deck.id, selectedTopicId === tid ? 0 : selectedTopicId);
          }
          showToast("🗑 Mavzu o'chirildi.");
        }
      });
    });
  }

  async function saveDeckEditMetadata() {
    if (!editingDeckData) return;
    const title = $("inpEditDeckTitle").value.trim();
    if (!title) {
      showToast("Baza nomini kiriting.");
      return;
    }
    const payload = {
      title,
      group_name: $("inpEditDeckGroup").value.trim(),
      subject: $("inpEditDeckSubject").value.trim() || "Umumiy",
      description: $("inpEditDeckDesc").value.trim(),
    };
    if (currentUser && currentUser.is_admin) {
      payload.is_public = $("chkEditDeckPublic").checked;
    }
    const btn = $("btnSaveDeckMeta");
    btn.disabled = true;
    const { data } = await api(`/api/decks/${editingDeckData.deck.id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    btn.disabled = false;
    if (!data.ok) {
      showToast(data.error || "Saqlashda xatolik");
      return;
    }
    editingDeckData.deck = { ...editingDeckData.deck, ...data.deck };
    $("deckEditModalHeading").textContent = `✎ Tahrirlash: ${editingDeckData.deck.title}`;
    await loadLibraryDecks();
    if (activeDeckData && activeDeckData.deck.id === editingDeckData.deck.id) {
      activeDeckData.deck = { ...activeDeckData.deck, ...data.deck };
      $("studyDeckTitle").textContent = activeDeckData.deck.title;
      $("studyDeckSubject").textContent = activeDeckData.deck.subject || "Umumiy";
      const grp = (activeDeckData.deck.group_name || "").trim();
      $("studyDeckGroupBadge").textContent = grp ? `📁 ${grp}` : "";
      $("studyDeckGroupBadge").classList.toggle("hidden", !grp);
    }
    showToast("💾 Baza ma'lumotlari saqlandi!");
  }

  // ------------------------------------------------------------------
  // Group & Merge Studio (#modalGroupDecks)
  // ------------------------------------------------------------------
  function setOrganizeMode(mode) {
    organizeActiveMode = mode;
    document.querySelectorAll("[data-orgmode]").forEach(b => {
      b.classList.toggle("active", b.getAttribute("data-orgmode") === mode);
    });
    $("orgTabGroup").classList.toggle("hidden", mode !== "group");
    $("orgTabMerge").classList.toggle("hidden", mode !== "merge");
  }

  function updateMergeSuggestionsFromSelection() {
    if (mergeTitleEditedManually) return;
    const chosen = myDecks.concat(publicDecks).filter(d => organizeSelectedIds.has(d.id));
    if (!chosen.length) {
      $("inpMergeTitle").value = "";
      return;
    }
    const grp = ($("inpMergeGroup").value || chosen.map(d => (d.group_name || "").trim()).find(Boolean) || "").trim();
    if (grp && !$("inpMergeGroup").value) $("inpMergeGroup").value = grp;
    const names = chosen.map(d => d.title.trim()).slice(0, 3).join(", ");
    const suffix = chosen.length > 3 ? ` (+${chosen.length - 3})` : "";
    $("inpMergeTitle").value = grp ? `${grp} — ${names}${suffix}` : `${names}${suffix}`;
    if (!$("inpMergeSubject").value) {
      $("inpMergeSubject").value = grp ? `${grp} fanlari` : "Birlashtirilgan fanlar";
    }
  }

  function renderOrganizeDecksList() {
    const q = ($("inpOrganizeFilter").value || "").trim().toLowerCase();
    const allDecks = myDecks.concat(publicDecks);
    const filtered = allDecks.filter(d => {
      if (!q) return true;
      return (d.title || "").toLowerCase().includes(q) || (d.subject || "").toLowerCase().includes(q) || (d.group_name || "").toLowerCase().includes(q);
    });

    $("orgSelectedCounter").textContent = `${organizeSelectedIds.size} ta tanlandi`;
    const box = $("organizeDecksList");
    if (!filtered.length) {
      box.innerHTML = `<div style="font-size:12.5px; color:var(--muted); padding:10px">Bazalar topilmadi.</div>`;
      return;
    }
    box.innerHTML = filtered.map(d => {
      const checked = organizeSelectedIds.has(d.id);
      const grp = (d.group_name || "").trim();
      return `
        <label class="organize-deck-row ${checked ? "checked" : ""}">
          <div style="display:flex; align-items:center; gap:9px; min-width:0; flex:1">
            <input type="checkbox" class="deck-select-chk" data-org-chk="${d.id}" ${checked ? "checked" : ""} />
            <div style="min-width:0">
              <div style="font-weight:700; font-size:13px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis">${esc(d.title)}</div>
              <div style="font-size:11px; color:var(--muted)">
                ${grp ? `📁 ${esc(grp)} · ` : ""}${esc(d.subject || "Umumiy")} · ${d.total_cards} savol${!d.can_edit ? " · 🌍 Umumiy" : ""}
              </div>
            </div>
          </div>
          <span class="badge badge-muted">${d.total_topics} mavzu</span>
        </label>
      `;
    }).join("");

    box.querySelectorAll("[data-org-chk]").forEach(chk => {
      chk.addEventListener("change", () => {
        const id = Number(chk.getAttribute("data-org-chk"));
        if (chk.checked) organizeSelectedIds.add(id);
        else organizeSelectedIds.delete(id);
        const row = chk.closest(".organize-deck-row");
        if (row) row.classList.toggle("checked", chk.checked);
        $("orgSelectedCounter").textContent = `${organizeSelectedIds.size} ta tanlandi`;
        updateMergeSuggestionsFromSelection();
      });
    });
  }

  function openGroupDecksModal(preselectedIds = [], mode = "group", defaultGroup = "") {
    if (!currentUser) {
      openAuthModal(true);
      showToast("Bazalarni guruhlash uchun tizimga kiring!");
      return;
    }
    const allDecks = myDecks.concat(publicDecks);
    if (!allDecks.length) {
      showToast("Avval kamida bitta baza yuklang.");
      return;
    }
    organizeSelectedIds = new Set(preselectedIds.length ? preselectedIds : Array.from(selectedDeckIds));
    mergeTitleEditedManually = false;
    $("inpOrganizeFilter").value = "";
    $("inpOrgGroupName").value = defaultGroup;
    $("inpMergeGroup").value = defaultGroup;
    $("inpMergeSubject").value = defaultGroup ? `${defaultGroup} fanlari` : "";
    $("chkMergeDeleteOriginals").checked = false;
    $("mergePublicWrap").classList.toggle("hidden", !(currentUser && currentUser.is_admin));
    $("chkMergePublic").checked = false;
    renderQuickCourseChips("orgGroupQuickChips", "inpOrgGroupName");
    setOrganizeMode(mode);
    renderOrganizeDecksList();
    updateMergeSuggestionsFromSelection();
    $("modalGroupDecks").classList.remove("hidden");
  }

  async function applyBulkGroupAction() {
    const ids = Array.from(organizeSelectedIds);
    if (!ids.length) {
      showToast("Kamida bitta baza tanlang.");
      return;
    }
    const groupName = $("inpOrgGroupName").value.trim();
    const btn = $("btnApplyBulkGroup");
    btn.disabled = true;
    const { data } = await api("/api/decks/bulk-group", {
      method: "POST",
      body: JSON.stringify({ deck_ids: ids, group_name: groupName }),
    });
    btn.disabled = false;
    if (!data.ok) {
      showToast(data.error || "Guruhlashda xatolik");
      return;
    }
    if (data.updated === 0) {
      showToast("Faqat o'zingiz yaratgan bazalarni guruh papkasiga ko'chira olasiz (umumiylarini 🔀 Birlashtirish bilan nusxalab jamlang!).");
      return;
    }
    $("modalGroupDecks").classList.add("hidden");
    deckSelectMode = false;
    selectedDeckIds.clear();
    if (groupName) activeCourseFilter = groupName;
    showToast(groupName ? `📁 ${data.updated} ta baza "${groupName}" guruhiga biriktirildi!` : `✓ ${data.updated} ta baza guruhdan chiqarildi.`);
    await loadLibraryDecks();
  }

  async function applyMergeDecksAction() {
    const ids = Array.from(organizeSelectedIds);
    if (ids.length < 2) {
      showToast("Bitta bazaga birlashtirish uchun kamida 2 ta baza tanlang.");
      return;
    }
    const title = $("inpMergeTitle").value.trim();
    const groupName = $("inpMergeGroup").value.trim();
    const subject = $("inpMergeSubject").value.trim();
    const delOrig = $("chkMergeDeleteOriginals").checked;
    if (delOrig) {
      const ok = await uiConfirm(`Birlashtirilgandan so'ng tanlangan o'zingizning ${ids.length} ta alohida bazalaringiz o'chirilsinmi?`, "Eskilarini o'chirish");
      if (!ok) return;
    }
    const btn = $("btnApplyMergeDecks");
    btn.disabled = true;
    btn.textContent = "⏳ Birlashtirilmoqda...";
    const { data } = await api("/api/decks/merge", {
      method: "POST",
      body: JSON.stringify({
        deck_ids: ids,
        title,
        group_name: groupName,
        subject,
        delete_originals: delOrig,
        is_public: currentUser && currentUser.is_admin ? $("chkMergePublic").checked : false,
      }),
    });
    btn.disabled = false;
    btn.textContent = "🔀 Tanlanganlarni Bitta Bazaga Birlashtirish";
    if (!data.ok) {
      showToast(data.error || "Birlashtirishda xatolik");
      return;
    }
    $("modalGroupDecks").classList.add("hidden");
    deckSelectMode = false;
    selectedDeckIds.clear();
    if (groupName) activeCourseFilter = groupName;
    showToast(`🎉 Birlashgan "${data.deck.title}" bazasi yaratildi (${data.deck.total_cards} ta savol)!`);
    await loadLibraryDecks();
    openDeck(data.deck.id);
  }

  // ------------------------------------------------------------------
  // Add / Edit Visual Card Modal (#modalCardEdit)
  // ------------------------------------------------------------------
  function openCardEditModal(card = null) {
    if (!activeDeckData || !activeDeckData.deck.can_edit) return;
    editingCardRef = card;
    cardEditImageUrl = card ? (card.img || "") : "";
    cardEditPendingDataUrl = "";
    cardEditAiExplain = null;

    $("inpCardEditImg").value = "";
    $("inpCardEditCam").value = "";
    $("cardEditTitle").textContent = card ? `✎ Savol #${card.pos} va Rasmni tahrirlash` : "📸 Bazaga yangi savol / rasm qo'shish";
    $("btnDeleteCard").classList.toggle("hidden", !card);
    $("cardEditTopicWrap").classList.toggle("hidden", Boolean(card));

    if (!card) {
      const selT = $("selCardEditTopic");
      selT.innerHTML = activeDeckData.topics.map(t => `<option value="${t.id}">${esc(t.title)}</option>`).join("");
      if (selectedTopicId > 0) selT.value = String(selectedTopicId);
    }

    $("inpCardEditQ").value = card ? card.q : "";
    $("inpCardEditC").value = card ? (card.c || []).join("\n") : "";
    $("inpCardEditW").value = card ? (card.w || []).join("\n") : "";
    $("inpCardEditNote").value = card ? (card.n || "") : "";

    refreshCardEditImageUI();
    $("modalCardEdit").classList.remove("hidden");
  }

  function refreshCardEditImageUI() {
    const src = cardEditPendingDataUrl || cardEditImageUrl;
    $("cardEditImgPreviewWrap").classList.toggle("hidden", !src);
    $("btnCardEditRemoveImg").classList.toggle("hidden", !src);
    $("btnCardEditAiFill").classList.toggle("hidden", !cardEditPendingDataUrl);
    if (src) $("cardEditImgPreview").src = src;
  }

  async function handleCardEditFilePicked(file) {
    if (!file) return;
    try {
      cardEditPendingDataUrl = await compressImageFile(file, 1200, 0.82);
      refreshCardEditImageUI();
      showToast("🖼 Rasm biriktirildi!");
    } catch (e) {
      showToast("Rasmni o'qishda xatolik");
    }
  }

  async function runCardEditAiFill() {
    if (!cardEditPendingDataUrl) return;
    const btn = $("btnCardEditAiFill");
    btn.disabled = true;
    btn.textContent = "⏳ AI tahlil qilmoqda...";

    const { data } = await api("/api/baza/vision-parse", {
      method: "POST",
      body: JSON.stringify({
        data_url: cardEditPendingDataUrl,
        mode: "auto",
        hint: $("inpCardEditC").value.trim(),
      }),
    });

    btn.disabled = false;
    btn.textContent = "✨ Rasmdan AI savol tuzish";

    if (!data.ok || !data.cards || !data.cards.length) {
      showToast(data.error || "AI savol tuza olmadi");
      return;
    }

    const first = data.cards[0];
    if (data.media && data.media.url) {
      cardEditImageUrl = data.media.url;
      cardEditPendingDataUrl = "";
    }
    $("inpCardEditQ").value = first.q || "";
    $("inpCardEditC").value = (first.c || []).join("\n");
    $("inpCardEditW").value = (first.w || []).join("\n");
    cardEditAiExplain = first.x || null;
    refreshCardEditImageUI();
    showToast("✨ AI savol va javoblarni to'ldirdi!");
  }

  async function saveCardEditModal() {
    if (!activeDeckData) return;
    const q = $("inpCardEditQ").value.trim();
    const cList = $("inpCardEditC").value.split(/\n/).map(s => s.trim()).filter(Boolean);
    let wList = $("inpCardEditW").value.split(/\n/).map(s => s.trim()).filter(Boolean);
    const note = $("inpCardEditNote").value.trim();

    if (!cList.length) {
      showToast("Kamida 1 ta to'g'ri javob kiriting!");
      return;
    }
    if (!wList.length) {
      // Auto-pick 3 distractors from other cards in the same deck!
      const otherAnswers = [];
      activeDeckData.cards.forEach(c => {
        if (!editingCardRef || c.id !== editingCardRef.id) {
          (c.c || []).forEach(ans => {
            if (!cList.includes(ans) && !otherAnswers.includes(ans)) otherAnswers.push(ans);
          });
        }
      });
      wList = shuffle(otherAnswers).slice(0, 3);
      if (!wList.length) {
        wList = ["Yuqoridagilarning barchasi", "To'g'ri javob yo'q", "Norma"];
      }
    }

    const btn = $("btnSaveCardEdit");
    btn.disabled = true;
    btn.textContent = "⏳ Saqlanmoqda...";

    let finalImgUrl = cardEditImageUrl;
    if (cardEditPendingDataUrl) {
      const { data: upRes } = await api("/api/media/upload", {
        method: "POST",
        body: JSON.stringify({ data_url: cardEditPendingDataUrl, deck_id: activeDeckData.deck.id }),
      });
      if (!upRes.ok || !upRes.media) {
        btn.disabled = false;
        btn.textContent = "💾 Saqlash";
        showToast(upRes.error || "Rasmni saqlashda xatolik");
        return;
      }
      finalImgUrl = upRes.media.url;
    }

    const finalQ = q || (finalImgUrl ? "Rasmda ko'rsatilgan savolga to'g'ri javobni toping:" : "");
    if (!finalQ) {
      btn.disabled = false;
      btn.textContent = "💾 Saqlash";
      showToast("Savol matnini kiriting yoki rasm yuklang!");
      return;
    }

    if (editingCardRef) {
      const imgChanged = finalImgUrl !== (editingCardRef.img || "");
      const payload = {
        q: finalQ,
        c: cList,
        w: wList,
        n: note,
        img: finalImgUrl,
      };
      if (imgChanged) payload.occlusions = [];
      const { data } = await api(`/api/cards/${editingCardRef.id}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      btn.disabled = false;
      btn.textContent = "💾 Saqlash";
      if (!data.ok) {
        showToast(data.error || "Saqlashda xatolik");
        return;
      }
      Object.assign(editingCardRef, data.card);
      $("modalCardEdit").classList.add("hidden");
      showToast("✓ Savol yangilandi!");
      renderStudySubView();
    } else {
      const topicId = Number($("selCardEditTopic").value || selectedTopicId || 0);
      const { data } = await api(`/api/decks/${activeDeckData.deck.id}/cards`, {
        method: "POST",
        body: JSON.stringify({
          topic_id: topicId,
          cards: [{ q: finalQ, c: cList, w: wList, n: note, img: finalImgUrl, x: cardEditAiExplain }],
        }),
      });
      btn.disabled = false;
      btn.textContent = "💾 Saqlash";
      if (!data.ok) {
        showToast(data.error || "Qo'shishda xatolik");
        return;
      }
      $("modalCardEdit").classList.add("hidden");
      showToast("🎉 Yangi savol qo'shildi!");
      await openDeck(activeDeckData.deck.id, selectedTopicId);
    }
  }

  async function deleteEditingCard() {
    if (!editingCardRef || !activeDeckData) return;
    const yes = await uiConfirm("Ushbu savolni bazadan o'chirmoqchimisiz?", "Savolni o'chirish");
    if (!yes) return;
    const { data } = await api(`/api/cards/${editingCardRef.id}`, { method: "DELETE" });
    if (data.ok) {
      $("modalCardEdit").classList.add("hidden");
      showToast("🗑 Savol o'chirildi.");
      await openDeck(activeDeckData.deck.id, selectedTopicId);
    }
  }

  // ------------------------------------------------------------------
  // Interactive Image Occlusion Editor (#modalOcclusion — Touch & Mouse!)
  // ------------------------------------------------------------------
  function openOcclusionEditor(card) {
    if (!card || !card.img) return;
    occlTargetCard = card;
    occlDraftBoxes = Array.isArray(card.occlusions) ? card.occlusions.map(b => Object.assign({}, b)) : [];
    $("occlEditorImg").src = card.img;
    renderOcclusionDraftBoxes();
    $("modalOcclusion").classList.remove("hidden");
  }

  function renderOcclusionDraftBoxes(tempRect = null) {
    const layer = $("occlBoxesLayer");
    const all = occlDraftBoxes.map((b, idx) => `
      <div class="occl-edit-box" data-occl-idx="${idx}"
           style="left:${(b.x * 100).toFixed(2)}%;top:${(b.y * 100).toFixed(2)}%;width:${(b.w * 100).toFixed(2)}%;height:${(b.h * 100).toFixed(2)}%">
        #${idx + 1} ✕
      </div>
    `).join("");

    const tempHtml = tempRect ? `
      <div class="occl-edit-box" style="pointer-events:none; opacity:0.65; left:${(tempRect.x * 100).toFixed(2)}%;top:${(tempRect.y * 100).toFixed(2)}%;width:${(tempRect.w * 100).toFixed(2)}%;height:${(tempRect.h * 100).toFixed(2)}%">+</div>
    ` : "";

    layer.innerHTML = all + tempHtml;
    layer.querySelectorAll("[data-occl-idx]").forEach(el => {
      el.addEventListener("pointerdown", e => e.stopPropagation());
      el.addEventListener("click", e => {
        e.stopPropagation();
        const idx = Number(el.getAttribute("data-occl-idx"));
        occlDraftBoxes.splice(idx, 1);
        renderOcclusionDraftBoxes();
      });
    });
  }

  function initOcclusionPointerDrawing() {
    const stage = $("occlEditorStage");
    let dragStart = null;

    function normPoint(e) {
      const rect = $("occlEditorImg").getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
      return { x, y };
    }

    stage.addEventListener("pointerdown", e => {
      if (e.target.hasAttribute("data-occl-idx")) return;
      const pt = normPoint(e);
      if (!pt) return;
      e.preventDefault();
      dragStart = pt;
      try { stage.setPointerCapture(e.pointerId); } catch (err) {}
    });

    stage.addEventListener("pointermove", e => {
      if (!dragStart) return;
      const pt = normPoint(e);
      if (!pt) return;
      e.preventDefault();
      const x = Math.min(dragStart.x, pt.x);
      const y = Math.min(dragStart.y, pt.y);
      const w = Math.abs(pt.x - dragStart.x);
      const h = Math.abs(pt.y - dragStart.y);
      if (w > 0.015 && h > 0.015) {
        renderOcclusionDraftBoxes({ x, y, w, h });
      }
    });

    function endDrag(e) {
      if (!dragStart) return;
      const pt = normPoint(e) || dragStart;
      const x = Math.min(dragStart.x, pt.x);
      const y = Math.min(dragStart.y, pt.y);
      const w = Math.abs(pt.x - dragStart.x);
      const h = Math.abs(pt.y - dragStart.y);
      dragStart = null;
      if (w >= 0.025 && h >= 0.02) {
        occlDraftBoxes.push({
          id: "m" + (occlDraftBoxes.length + 1),
          x: Number(x.toFixed(4)),
          y: Number(y.toFixed(4)),
          w: Number(w.toFixed(4)),
          h: Number(h.toFixed(4)),
          label: String(occlDraftBoxes.length + 1),
        });
        haptic("light");
      }
      renderOcclusionDraftBoxes();
    }

    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", () => {
      dragStart = null;
      renderOcclusionDraftBoxes();
    });
  }

  async function saveOcclusionMasks() {
    if (!occlTargetCard) return;
    const btn = $("btnOcclSave");
    btn.disabled = true;
    btn.textContent = "⏳ Saqlanmoqda...";

    const { data } = await api(`/api/cards/${occlTargetCard.id}`, {
      method: "PATCH",
      body: JSON.stringify({ occlusions: occlDraftBoxes }),
    });

    btn.disabled = false;
    btn.textContent = "💾 Yashirishlarni saqlash";

    if (!data.ok) {
      showToast(data.error || "Xatolik");
      return;
    }
    occlTargetCard.occlusions = data.card.occlusions || [];
    $("modalOcclusion").classList.add("hidden");
    showToast(`🎭 ${occlTargetCard.occlusions.length} ta yashirish stikeri saqlandi!`);
    renderStudySubView();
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
    await syncGuestSrsToServer();
    await refreshConfigState();
    showToast(`Xush kelibsiz, ${currentUser.full_name}!`);
    await Promise.all([loadLibraryDecks(), loadHomeLeaderboard()]);
    if (activeDeckData) openDeck(activeDeckData.deck.id, selectedTopicId);
    if (pendingAutoApplyPromoCode) {
      const autoCode = pendingAutoApplyPromoCode;
      pendingAutoApplyPromoCode = "";
      openPayModal(autoCode);
    }
  }

  // ------------------------------------------------------------------
  // Payment Modal (Card Transfer + Receipt Upload + Auto Poll + Promo)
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
      b.innerHTML = `<b>⏳ Chekingiz yuborilgan va ko'rib chiqilmoqda!</b><br><span style="font-size:12px">Admin tasdiqlashi bilan shu sahifaning o'zida Premium avtomatik yonadi.</span>`;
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
        `Kartaga atigi <b>${fmtUzs(appliedPromo.final_price_uzs)}</b> o'tkazib chek yuklang.`;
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
      btnQuick.textContent = `🔥 -${featuredPromo.discount_percent}% (${featuredPromo.code})`;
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
        haptic("success");
        showToast("🎉 To'lovingiz tasdiqlandi! To'liq Premium kirish ochildi!");
        if (activeDeckData) openDeck(activeDeckData.deck.id, selectedTopicId);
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

    haptic("success");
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
      if (activeDeckData) openDeck(activeDeckData.deck.id, selectedTopicId);
    }, 900);
  }

  // ------------------------------------------------------------------
  // Admin Dashboard (Lazy Receipt Image Loading + Admin Password Change)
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
    await Promise.all([refreshConfigState(), loadLibraryDecks()]);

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
    $("admNewPassword").value = "";
    $("admCfgTestMode").value = s.payment_test_mode || "false";
    $("admClickService").value = s.click_service_id || "";
    $("admClickMerchant").value = s.click_merchant_id || "";
    $("admClickSecret").value = s.click_secret_key || "";
    $("admPaymeMerchant").value = s.payme_merchant_id || "";
    $("admPaymeSecret").value = s.payme_secret_key || "";
    $("admSupportTg").value = s.support_telegram || "";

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
            <button class="btn btn-outline btn-sm" data-zoom-req="${r.id}">🖼 Chekni ko'rish</button>
          </td>
          <td>${statusBadge}</td>
          <td>
            ${r.status === "pending" ? `
              <div style="display:flex; gap:6px; flex-wrap:wrap">
                <button class="btn btn-green btn-sm" data-rev-id="${r.id}" data-rev-act="approve">✓ Tasdiqlash</button>
                <button class="btn btn-danger btn-sm" data-rev-id="${r.id}" data-rev-act="reject">✕ Rad etish</button>
              </div>
            ` : "—"}
          </td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="6" style="color:var(--muted); text-align:center; padding:18px">Hozircha kelgan cheklar yo'q</td></tr>`;

    $("admReceiptsTable").querySelectorAll("[data-zoom-req]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const rid = Number(btn.getAttribute("data-zoom-req"));
        const found = reqs.find(x => x.id === rid);
        btn.disabled = true;
        const { data: recData } = await api(`/api/admin/receipts/${rid}`);
        btn.disabled = false;
        if (!recData.ok || !recData.receipt_data_url) {
          showToast("Chek rasmi topilmadi");
          return;
        }
        openImageZoom(
          recData.receipt_data_url,
          found ? `#${found.id} — ${found.full_name} (${found.phone})` : `Chek #${rid}`
        );
      });
    });

    $("admReceiptsTable").querySelectorAll("[data-rev-id]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const rid = Number(btn.getAttribute("data-rev-id"));
        const act = btn.getAttribute("data-rev-act");
        let note = "";
        if (act === "reject") {
          const inp = await uiPrompt("Rad etish sababi (ixtiyoriy):", "To'lov cheki tasdiqlanmadi", "Rad etish");
          if (inp === null) return;
          note = inp;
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
        ? '<span class="badge badge-primary">100% (VIP)</span>'
        : `<span class="badge badge-amber">-${pct}% (${fmtUzs(discPrice)})</span>`;
      const featBtn = p.is_featured
        ? `<button class="btn btn-amber btn-sm" data-feat-promo="${p.id}" data-feat-val="0">🔥 Faol</button>`
        : `<button class="btn btn-outline btn-sm" data-feat-promo="${p.id}" data-feat-val="1">Bannerga</button>`;

      return `
        <tr>
          <td><b><code>${esc(p.code)}</code></b></td>
          <td>${pctBadge}</td>
          <td><b>${p.used_count} / ${p.max_uses}</b> <span style="font-size:11.5px; color:var(--muted)">(Qoldi: ${rem})</span></td>
          <td>${featBtn}</td>
          <td>${p.used_count < p.max_uses ? '<span class="badge badge-green">Faol</span>' : '<span class="badge badge-muted">Tugagan</span>'}</td>
          <td><button class="btn btn-danger btn-sm" data-del-promo="${p.id}">O'chirish</button></td>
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
          ${!u.is_admin ? `<button class="btn btn-outline btn-sm" data-tog-uid="${u.id}" data-tog-val="${u.is_paid ? 0 : 1}">
            ${u.is_paid ? "O'chirish" : "✓ Premium yoqish"}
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
  // Event Listeners & iPhone Swipe Gestures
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

  $("btnNavUpload").addEventListener("click", () => openUploadModal("doc"));
  $("btnHeroUpload").addEventListener("click", () => openUploadModal("doc"));
  $("btnHeroPhotoUpload").addEventListener("click", () => openUploadModal("photo"));
  $("btnUploadSmall").addEventListener("click", () => openUploadModal("doc"));
  $("btnUploadPhotoSmall").addEventListener("click", () => openUploadModal("photo"));

  // Mobile Bottom Tab Bar bindings
  document.querySelectorAll("[data-mobnav]").forEach(btn => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-mobnav");
      haptic("light");
      if (target === "library") {
        switchMainView("library");
        loadLibraryDecks();
        loadHomeLeaderboard();
      } else if (target === "upload") {
        openUploadModal("photo");
      } else if (target === "leaderboard") {
        openFullLeaderboard("");
      } else if (target === "account") {
        if (!currentUser) {
          openAuthModal(false);
        } else if (!currentUser.is_paid && !currentUser.is_admin) {
          openPayModal(featuredPromo ? featuredPromo.code : "");
        } else if (currentUser.is_admin) {
          openAdminDashboard();
        } else {
          $("btnNavAuth").click();
        }
      }
    });
  });

  $("btnNavUpgrade").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnHeroBuy").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnHeroApplyPromo").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnDemoUnlock").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));
  $("btnUnlockFromCard").addEventListener("click", () => openPayModal(featuredPromo ? featuredPromo.code : ""));

  $("btnNavAdmin").addEventListener("click", openAdminDashboard);
  $("btnAdminClose").addEventListener("click", () => switchMainView("library"));

  $("btnNavAuth").addEventListener("click", async () => {
    if (currentUser) {
      const yes = await uiConfirm(`${currentUser.full_name} hisobidan chiqmoqchimisiz?`, "Hisobdan chiqish");
      if (!yes) return;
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

  // Library Search, Course Selection & Deck/Group Modals bindings
  $("inpLibSearch").addEventListener("input", e => {
    libSearchQuery = e.target.value || "";
    renderLibrarySections();
  });
  $("btnToggleSelectMode").addEventListener("click", () => {
    deckSelectMode = !deckSelectMode;
    if (!deckSelectMode) selectedDeckIds.clear();
    renderLibrarySections();
  });
  $("btnBulkCancelSelect").addEventListener("click", () => {
    deckSelectMode = false;
    selectedDeckIds.clear();
    renderLibrarySections();
  });
  $("btnOpenOrganizeModal").addEventListener("click", () => openGroupDecksModal([], "group"));
  $("btnBulkAssignGroup").addEventListener("click", () => openGroupDecksModal(Array.from(selectedDeckIds), "group"));
  $("btnBulkMergeDecks").addEventListener("click", () => openGroupDecksModal(Array.from(selectedDeckIds), "merge"));

  $("btnStudyEditDeck").addEventListener("click", () => {
    if (activeDeckData && activeDeckData.deck) openDeckEditModal(activeDeckData.deck.id);
  });
  $("btnCloseDeckEdit").addEventListener("click", () => $("modalDeckEdit").classList.add("hidden"));
  $("btnSaveDeckMeta").addEventListener("click", saveDeckEditMetadata);
  $("btnEditDeckAppendFile").addEventListener("click", () => {
    if (!editingDeckData) return;
    const targetDeck = editingDeckData.deck;
    $("modalDeckEdit").classList.add("hidden");
    openUploadModal("doc", targetDeck);
  });
  $("btnOpenDeckFromEdit").addEventListener("click", () => {
    if (!editingDeckData) return;
    const did = editingDeckData.deck.id;
    $("modalDeckEdit").classList.add("hidden");
    openDeck(did);
  });
  $("btnDeleteDeckFromEdit").addEventListener("click", async () => {
    if (!editingDeckData) return;
    const did = editingDeckData.deck.id;
    const yes = await uiConfirm(`"${editingDeckData.deck.title}" bazasi butunlay o'chirilsinmi?`, "Bazani o'chirish");
    if (!yes) return;
    const { data } = await api(`/api/decks/${did}`, { method: "DELETE" });
    if (data.ok) {
      $("modalDeckEdit").classList.add("hidden");
      showToast("🗑 Baza o'chirildi.");
      await loadLibraryDecks();
      if (activeDeckData && activeDeckData.deck.id === did) {
        activeDeckData = null;
        switchMainView("library");
      }
    }
  });

  $("btnCloseGroupDecks").addEventListener("click", () => $("modalGroupDecks").classList.add("hidden"));
  $("inpOrganizeFilter").addEventListener("input", renderOrganizeDecksList);
  $("btnOrgSelectAll").addEventListener("click", () => {
    myDecks.concat(publicDecks).forEach(d => organizeSelectedIds.add(d.id));
    renderOrganizeDecksList();
    updateMergeSuggestionsFromSelection();
  });
  $("btnOrgSelectClear").addEventListener("click", () => {
    organizeSelectedIds.clear();
    renderOrganizeDecksList();
    updateMergeSuggestionsFromSelection();
  });
  document.querySelectorAll("[data-orgmode]").forEach(btn => {
    btn.addEventListener("click", () => setOrganizeMode(btn.getAttribute("data-orgmode")));
  });
  $("inpMergeTitle").addEventListener("input", () => {
    mergeTitleEditedManually = Boolean($("inpMergeTitle").value.trim());
  });
  $("inpMergeGroup").addEventListener("input", updateMergeSuggestionsFromSelection);
  $("btnApplyBulkGroup").addEventListener("click", applyBulkGroupAction);
  $("btnApplyMergeDecks").addEventListener("click", applyMergeDecksAction);

  // Auth modal bindings
  $("btnCloseAuth").addEventListener("click", () => $("modalAuth").classList.add("hidden"));
  $("tabAuthLogin").addEventListener("click", () => { isRegisterMode = false; syncAuthTabs(); });
  $("tabAuthReg").addEventListener("click", () => { isRegisterMode = true; syncAuthTabs(); });
  $("btnSubmitAuth").addEventListener("click", submitAuth);

  // Upload & Photo Studio bindings
  $("btnCloseUpload").addEventListener("click", () => {
    appendTargetDeckId = 0;
    $("modalUpload").classList.add("hidden");
  });
  document.querySelectorAll("[data-upsrc]").forEach(btn => {
    btn.addEventListener("click", () => setUploadSourceTab(btn.getAttribute("data-upsrc")));
  });
  $("inpBazaFile").addEventListener("change", e => handleFileChosen(e.target.files[0]));
  $("dropZone").addEventListener("dragover", e => { e.preventDefault(); $("dropZone").classList.add("dragover"); });
  $("dropZone").addEventListener("dragleave", () => $("dropZone").classList.remove("dragover"));
  $("dropZone").addEventListener("drop", e => {
    e.preventDefault();
    $("dropZone").classList.remove("dragover");
    if (e.dataTransfer.files[0]) handleFileChosen(e.dataTransfer.files[0]);
  });

  $("inpPhotoStudioFiles").addEventListener("change", e => {
    addPhotoFilesToStudio(e.target.files);
    e.target.value = "";
  });
  $("inpPhotoCameraFile").addEventListener("change", e => {
    addPhotoFilesToStudio(e.target.files);
    e.target.value = "";
  });
  $("btnRunAiOnDrafts").addEventListener("click", runAiVisionOnPhotoDrafts);
  $("btnContinuePhotoDeck").addEventListener("click", finalizePhotoStudioToStep2);

  $("btnAnalyzeBaza").addEventListener("click", analyzeUploadedBaza);
  $("btnConvertScannedPdf").addEventListener("click", importScannedPdfPagesToPhotoStudio);
  $("btnBackStep1").addEventListener("click", () => {
    $("uploadSourceTabs").classList.remove("hidden");
    setUploadSourceTab(uploadSourceTab);
  });
  $("btnSaveDeckFinal").addEventListener("click", saveAnalyzedBaza);

  // Clipboard Paste image support (Ctrl+V or iOS Paste inside Upload or CardEdit)
  document.addEventListener("paste", e => {
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) return;
    const imgFiles = [];
    for (let i = 0; i < items.length; i++) {
      if (items[i].type && items[i].type.startsWith("image/")) {
        const f = items[i].getAsFile();
        if (f) imgFiles.push(f);
      }
    }
    if (!imgFiles.length) return;
    if (!$("modalCardEdit").classList.contains("hidden")) {
      e.preventDefault();
      handleCardEditFilePicked(imgFiles[0]);
    } else if (!$("modalUpload").classList.contains("hidden")) {
      e.preventDefault();
      setUploadSourceTab("photo");
      addPhotoFilesToStudio(imgFiles);
    }
  });

  // Card Add / Edit Modal bindings
  $("btnDeckAiBatch").addEventListener("click", runDeckAiBatchInStudy);
  $("btnAddCardToDeck").addEventListener("click", () => openCardEditModal(null));
  $("btnAnkiAddImgEmpty").addEventListener("click", () => openCardEditModal(null));
  $("btnAnkiEditCard").addEventListener("click", () => openCardEditModal(currentStudyCard()));
  $("btnQuizEditCard").addEventListener("click", () => openCardEditModal(currentStudyCard()));
  $("btnCloseCardEdit").addEventListener("click", () => $("modalCardEdit").classList.add("hidden"));
  $("btnCancelCardEdit").addEventListener("click", () => $("modalCardEdit").classList.add("hidden"));
  $("inpCardEditImg").addEventListener("change", e => handleCardEditFilePicked(e.target.files[0]));
  $("inpCardEditCam").addEventListener("change", e => handleCardEditFilePicked(e.target.files[0]));
  $("btnCardEditRemoveImg").addEventListener("click", () => {
    cardEditImageUrl = "";
    cardEditPendingDataUrl = "";
    refreshCardEditImageUI();
  });
  $("btnCardEditAiFill").addEventListener("click", runCardEditAiFill);
  $("btnSaveCardEdit").addEventListener("click", saveCardEditModal);
  $("btnDeleteCard").addEventListener("click", deleteEditingCard);

  // Image Occlusion Editor bindings
  initOcclusionPointerDrawing();
  $("btnAnkiOcclude").addEventListener("click", () => openOcclusionEditor(currentStudyCard()));
  $("btnCloseOcclusion").addEventListener("click", () => $("modalOcclusion").classList.add("hidden"));
  $("btnOcclUndo").addEventListener("click", () => {
    occlDraftBoxes.pop();
    renderOcclusionDraftBoxes();
  });
  $("btnOcclClear").addEventListener("click", () => {
    occlDraftBoxes = [];
    renderOcclusionDraftBoxes();
  });
  $("btnOcclSave").addEventListener("click", saveOcclusionMasks);

  // Dedicated separate 🔍 Zoom button bindings (NO accidental tap-on-image or page pinch zoom!)
  $("btnAnkiZoom").addEventListener("click", () => {
    const c = currentStudyCard();
    const src = findPrimaryZoomSrcForCard(c);
    if (src) openImageZoom(src, c ? c.q : "Savol rasmi");
  });
  $("btnQuizZoom").addEventListener("click", () => {
    const c = currentStudyCard();
    const src = findPrimaryZoomSrcForCard(c);
    if (src) openImageZoom(src, c ? c.q : "Savol rasmi");
  });
  $("btnExamZoom").addEventListener("click", () => {
    const item = examQuestions[examPos];
    const src = item ? findPrimaryZoomSrcForCard(item.card) : "";
    if (src) openImageZoom(src, item.card.q || "Imtihon rasmi");
  });
  document.addEventListener("gesturestart", e => {
    if ($("modalReceiptZoom").classList.contains("hidden")) {
      e.preventDefault();
    }
  });

  // Lightbox Zoom bindings
  $("btnCloseZoom").addEventListener("click", () => $("modalReceiptZoom").classList.add("hidden"));
  $("btnZoomToggleScale").addEventListener("click", () => {
    isLightboxZoomed = !isLightboxZoomed;
    const img = $("zoomReceiptImg");
    if (isLightboxZoomed) {
      img.style.maxWidth = "none";
      img.style.width = "185%";
      $("btnZoomToggleScale").textContent = "🔍 1x";
    } else {
      img.style.maxWidth = "100%";
      img.style.width = "auto";
      $("btnZoomToggleScale").textContent = "🔍 2x";
    }
  });

  // Pay modal & Receipt bindings
  $("btnClosePay").addEventListener("click", () => $("modalPay").classList.add("hidden"));
  $("btnCopyCard").addEventListener("click", () => {
    const rawDigits = ($("uiCardNumber").textContent || "").replace(/\s+/g, "");
    copyTextSafe(rawDigits, `📋 Karta raqami nusxalandi: ${rawDigits}`);
  });
  $("inpReceiptFile").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    $("txtReceiptFile").textContent = `⏳ Tayyorlanmoqda: ${f.name}...`;
    try {
      pendingReceiptDataUrl = await compressImageFile(f, 1100, 0.8);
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
  $("btnToggleMobileTopics").addEventListener("click", () => {
    const aside = $("topicsAsideBox");
    aside.classList.toggle("mobile-collapsed");
    $("btnToggleMobileTopics").textContent = aside.classList.contains("mobile-collapsed")
      ? "📂 Mavzular ▾"
      : "📂 Yopish ▴";
  });

  $("btnBackToLib").addEventListener("click", () => {
    switchMainView("library");
    loadLibraryDecks();
    loadHomeLeaderboard();
  });

  $("btnShareDeck").addEventListener("click", () => {
    if (!activeDeckData) return;
    const shareUrl = `${window.location.origin}/?share=${activeDeckData.deck.share_code}`;
    shareOrCopyUrl(activeDeckData.deck.title, shareUrl);
  });

  $("btnResetDeckProgress").addEventListener("click", async () => {
    if (!activeDeckData) return;
    const yes = await uiConfirm("Ushbu bazadagi barcha yodlangan natijalaringizni nolga tushirmoqchimisiz?", "Progressni tozalash");
    if (!yes) return;
    if (currentUser) {
      await api("/api/srs/reset", { method: "POST", body: JSON.stringify({ deck_id: activeDeckData.deck.id }) });
    } else {
      localStorage.removeItem(GUEST_SRS_KEY);
    }
    openDeck(activeDeckData.deck.id, selectedTopicId);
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

  // iPhone Touch Swipe left/right on Anki Flashcard
  (() => {
    const ankiBox = $("subAnki");
    let sx = 0, sy = 0;
    ankiBox.addEventListener("touchstart", e => {
      if (e.touches.length !== 1) return;
      sx = e.touches[0].clientX;
      sy = e.touches[0].clientY;
    }, { passive: true });
    ankiBox.addEventListener("touchend", e => {
      if (!sx || e.changedTouches.length !== 1 || !studyQueue.length) return;
      const dx = e.changedTouches[0].clientX - sx;
      const dy = e.changedTouches[0].clientY - sy;
      sx = 0;
      if (Math.abs(dx) > 68 && Math.abs(dx) > Math.abs(dy) * 1.8) {
        haptic("light");
        if (dx < 0) $("btnAnkiNext").click();
        else $("btnAnkiPrev").click();
      }
    }, { passive: true });
  })();

  function toggleStarActiveCard() {
    const c = currentStudyCard();
    if (!c) return;
    c.srs.star = !c.srs.star;
    haptic("light");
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
  $("chkStudyOnlyImg").addEventListener("change", renderStudyBrowse);
  $("chkStudyShowWrong").addEventListener("change", renderStudyBrowse);

  // Admin bindings
  $("btnSaveAdminSettings").addEventListener("click", async () => {
    const payload = {
      card_number: $("admCfgCardNum").value,
      card_holder: $("admCfgCardHolder").value,
      platform_name: $("admCfgName").value,
      price_uzs: $("admCfgPrice").value,
      free_demo_limit: $("admCfgDemo").value,
      new_admin_password: $("admNewPassword").value.trim(),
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
      $("admNewPassword").value = "";
      await refreshConfigState();
      showToast("💾 Sozlamalar muvaffaqiyatli saqlandi!");
    } else {
      showToast(data.error || "Xatolik");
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
    const anyModalOpen = ["modalUpload", "modalAuth", "modalPay", "modalCardEdit", "modalOcclusion", "modalReceiptZoom", "modalDialog", "modalDeckEdit", "modalGroupDecks"]
      .some(id => !$(id).classList.contains("hidden"));
    if (anyModalOpen) return;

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
