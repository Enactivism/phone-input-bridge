(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  // Default to instant real-time sync (no Send button required)
  const prefs = {
    realtime: localStorage.getItem("pib_realtime") !== "0",
    skipPinyin: localStorage.getItem("pib_skip_pinyin") !== "0",
    autoClear: localStorage.getItem("pib_auto_clear") !== "0",
    autoClearMs: Number(localStorage.getItem("pib_auto_clear_ms") || 3000),
    allowDelete: localStorage.getItem("pib_allow_delete") === "1",
    autoSend: localStorage.getItem("pib_auto") === "1",
    delayMs: Number(localStorage.getItem("pib_delay_ms") || 1000),
    appendEnter: localStorage.getItem("pib_enter") === "1",
    appendSpace: localStorage.getItem("pib_space") === "1",
    terminalMode: localStorage.getItem("pib_term") === "1",
    enterSend: localStorage.getItem("pib_enter_send") !== "0",
  };

  const MAX_AUTO_DELETE = 6;
  const LIVE_DEBOUNCE_MS = 320;
  const ASCII_PINYIN_RE = /^[a-zA-Z0-9'\s\-.,]+$/;

  function genUtteranceId() {
    return `u_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  }

  let isComposing = false;
  let composingData = "";
  let syncedText = "";
  let utteranceId = genUtteranceId();
  let liveDebounceTimer = null;
  let idleClearTimer = null;
  let syncInFlight = false;
  let syncPending = false;
  let sendingManual = false;
  let autoTimer = null;
  let rafId = null;
  let countdownStart = 0;
  let toastTimer = null;

  function showToast(msg, kind = "") {
    const el = $("toastEl");
    el.textContent = msg;
    el.className = `toast ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2000);
  }

  function vibrate(ms = 14) {
    if (navigator.vibrate) {
      try {
        navigator.vibrate(ms);
      } catch {
        // ignore
      }
    }
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  function savePrefs() {
    localStorage.setItem("pib_realtime", prefs.realtime ? "1" : "0");
    localStorage.setItem("pib_skip_pinyin", prefs.skipPinyin ? "1" : "0");
    localStorage.setItem("pib_auto_clear", prefs.autoClear ? "1" : "0");
    localStorage.setItem("pib_auto_clear_ms", String(prefs.autoClearMs));
    localStorage.setItem("pib_allow_delete", prefs.allowDelete ? "1" : "0");
    localStorage.setItem("pib_auto", prefs.autoSend ? "1" : "0");
    localStorage.setItem("pib_delay_ms", String(prefs.delayMs));
    localStorage.setItem("pib_enter", prefs.appendEnter ? "1" : "0");
    localStorage.setItem("pib_space", prefs.appendSpace ? "1" : "0");
    localStorage.setItem("pib_term", prefs.terminalMode ? "1" : "0");
    localStorage.setItem("pib_enter_send", prefs.enterSend ? "1" : "0");
  }

  function formatDelayLabel(ms) {
    const sec = ms / 1000;
    return Number.isInteger(sec) ? `${sec} 秒` : `${sec.toFixed(1)} 秒`;
  }

  function setSyncBadge(text, state = "idle") {
    const el = $("syncStateBadge");
    el.textContent = text;
    el.dataset.state = state;
  }

  function syncUiPrefs() {
    // Toggle live vs manual strip
    $("liveControls").classList.toggle("hidden", !prefs.realtime);
    $("manualControls").classList.toggle("hidden", prefs.realtime);

    $("liveToggleBtn").classList.toggle("active", prefs.realtime);
    $("liveToggleBtn").setAttribute("aria-checked", String(prefs.realtime));
    $("liveToggleLabel").textContent = prefs.realtime ? "实时自动同步" : "已暂停同步";

    $("optRealtime").checked = prefs.realtime;
    $("optSkipPinyin").checked = prefs.skipPinyin;
    $("optAutoClear").checked = prefs.autoClear;
    $("optAllowDelete").checked = prefs.allowDelete;

    const btn = $("autoToggleBtn");
    btn.classList.toggle("active", prefs.autoSend);
    btn.setAttribute("aria-checked", String(prefs.autoSend));
    $("autoToggleLabel").textContent = `停顿 ${formatDelayLabel(prefs.delayMs)}自动发`;

    $("optEnter").checked = prefs.appendEnter;
    $("optSpace").checked = prefs.appendSpace;
    $("optTerminal").checked = prefs.terminalMode;
    $("optEnterSend").checked = prefs.enterSend;

    $("inputBox").placeholder = prefs.realtime
      ? "点此按住搜狗空格说话，有新内容即刻自动同步到电脑光标…"
      : "点此弹出搜狗输入法，按住空格说话…";

    for (const c of $("delayChips").querySelectorAll(".chip")) {
      c.classList.toggle("active", Number(c.dataset.ms) === prefs.delayMs);
    }

    if (prefs.realtime) {
      cancelAutoTimer();
      setSyncBadge(syncInFlight ? "同步中…" : "实时同步就绪", syncInFlight ? "busy" : "ok");
    } else {
      clearTimeout(liveDebounceTimer);
      liveDebounceTimer = null;
      cancelIdleClearTimer();
      setSyncBadge("手动模式", "idle");
    }
  }

  function updateCounter() {
    const val = $("inputBox").value;
    $("charCount").textContent = `${Array.from(val).length} 字`;
    $("clearBtn").classList.toggle("hidden", val.length === 0);
  }

  // ---- Unicode Code-Point Diff (handles CJK & emojis accurately) ----
  function computeDelta(prevStr, curStr) {
    const prev = Array.from(prevStr);
    const cur = Array.from(curStr);
    let lcp = 0;
    const minLen = Math.min(prev.length, cur.length);
    while (lcp < minLen && prev[lcp] === cur[lcp]) {
      lcp++;
    }
    return {
      deleteCount: prev.length - lcp,
      insertText: cur.slice(lcp).join(""),
    };
  }

  function computeSafeAppend(prevStr, curStr) {
    if (!curStr || curStr === prevStr) return "";
    if (curStr.startsWith(prevStr)) {
      return curStr.slice(prevStr.length);
    }
    const prev = Array.from(prevStr);
    const cur = Array.from(curStr);

    // When Sogou revises punctuation/words inside earlier text (e.g. inserts/removes "，"),
    // locate the longest matching tail of `prev` in `cur` and append only what comes after it.
    const maxCheck = Math.min(prev.length, cur.length);
    for (let len = maxCheck; len >= 2; len--) {
      const tail = prev.slice(prev.length - len);
      for (let pos = cur.length - len; pos >= 0; pos--) {
        let matched = true;
        for (let k = 0; k < len; k++) {
          if (cur[pos + k] !== tail[k]) {
            matched = false;
            break;
          }
        }
        if (matched) {
          return cur.slice(pos + len).join("");
        }
      }
    }

    // Handle Sogou merging spaced ASCII fragments (e.g. "h t" -> "html") without skipping "m"
    const stripWs = (s) => s.replace(/\s+/g, "").toLowerCase();
    const pn = stripWs(prevStr);
    const cn = stripWs(curStr);
    if (pn && cn.startsWith(pn)) {
      let seen = 0;
      let idx = 0;
      while (idx < cur.length && seen < pn.length) {
        if (!/\s/.test(cur[idx])) seen++;
        idx++;
      }
      return cur.slice(idx).join("");
    }

    if (cur.length <= prev.length) return "";
    return cur.slice(prev.length).join("");
  }

  function shouldHoldComposition() {
    if (!isComposing) return false;
    if (!prefs.skipPinyin) return false;
    // Sogou voice hold on some devices keeps composition active while inserting CJK text.
    // Only hold pure ASCII pinyin drafts (e.g. "ni'hao"); let Chinese voice text flow live!
    const sample = composingData || "";
    if (!sample) return true;
    return ASCII_PINYIN_RE.test(sample);
  }

  function cancelIdleClearTimer() {
    clearTimeout(idleClearTimer);
    idleClearTimer = null;
  }

  function scheduleIdleClear() {
    cancelIdleClearTimer();
    if (!prefs.realtime || !prefs.autoClear) return;
    const val = $("inputBox").value;
    if (!val.length) return;
    if (isComposing || syncInFlight) return;
    // Never clear unsynced text before it has landed safely on the PC
    if (val !== syncedText) return;

    idleClearTimer = setTimeout(() => {
      idleClearTimer = null;
      if (!prefs.realtime || !prefs.autoClear) return;
      if (isComposing || syncInFlight) return;
      const cur = $("inputBox").value;
      if (!cur.length || cur !== syncedText) return;
      $("inputBox").value = "";
      syncedText = "";
      utteranceId = genUtteranceId();
      composingData = "";
      updateCounter();
      setSyncBadge("已自动清空，可继续说", "ok");
    }, prefs.autoClearMs);
  }

  function scheduleLiveSync(immediate = false) {
    if (!prefs.realtime) return;
    clearTimeout(liveDebounceTimer);
    liveDebounceTimer = null;
    cancelIdleClearTimer();

    if (shouldHoldComposition()) {
      setSyncBadge("候选拼写中…", "busy");
      return;
    }

    const cur = $("inputBox").value;
    if (cur === syncedText) {
      if (!syncInFlight) {
        setSyncBadge("已同步", "ok");
        scheduleIdleClear();
      }
      return;
    }

    if (immediate) {
      flushLiveSync();
    } else {
      setSyncBadge("同步中…", "busy");
      liveDebounceTimer = setTimeout(() => {
        liveDebounceTimer = null;
        flushLiveSync();
      }, LIVE_DEBOUNCE_MS);
    }
  }

  async function flushLiveSync() {
    if (!prefs.realtime) return;
    if (shouldHoldComposition()) return;
    if (syncInFlight) {
      syncPending = true;
      return;
    }

    const cur = $("inputBox").value;
    if (cur === syncedText) {
      setSyncBadge("已同步", "ok");
      return;
    }

    // Safety: clearing the entire phone box never wipes a whole document on PC
    if (cur === "" && syncedText.length > 0) {
      syncedText = "";
      utteranceId = genUtteranceId();
      setSyncBadge("已清空（电脑保留）", "ok");
      return;
    }

    let safeDelete = 0;
    let safeInsert = "";
    if (prefs.allowDelete) {
      const { deleteCount, insertText } = computeDelta(syncedText, cur);
      if (deleteCount === 0 && !insertText) {
        syncedText = cur;
        setSyncBadge("已同步", "ok");
        return;
      }
      if (deleteCount > MAX_AUTO_DELETE) {
        safeDelete = 0;
        safeInsert = computeSafeAppend(syncedText, cur);
      } else if (!insertText && cur.length === 0) {
        safeDelete = 0;
        safeInsert = "";
      } else {
        safeDelete = deleteCount;
        safeInsert = insertText;
      }
    } else {
      // Send fallback append-only insert_text for older servers, while also passing
      // utterance_id + full_text so the server can safely apply IME corrections
      // (e.g. Sogou rewriting Chinese misrecognition into English) without touching
      // pre-existing PC text.
      safeDelete = 0;
      safeInsert = computeSafeAppend(syncedText, cur);
    }

    syncInFlight = true;
    syncPending = false;
    setSyncBadge("同步中…", "busy");
    $("countdownBar").style.width = "100%";

    const snapshot = cur;
    const reqUtteranceId = utteranceId;
    try {
      const res = await api("/api/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          utterance_id: reqUtteranceId,
          full_text: snapshot,
          delete_count: safeDelete,
          insert_text: safeInsert,
        }),
      });
      if (res.ok) {
        syncedText = snapshot;
        setSyncBadge(res.corrected || res.revised ? "已同步纠错" : "已同步", "ok");
        scheduleIdleClear();
      } else {
        setSyncBadge("同步失败", "err");
        showToast(res.error || "同步失败", "err");
      }
    } catch (err) {
      setSyncBadge("同步失败", "err");
      showToast(err.message || "网络异常", "err");
    } finally {
      syncInFlight = false;
      setTimeout(() => {
        if (!syncInFlight && !autoTimer) $("countdownBar").style.width = "0%";
      }, 160);
      if (syncPending || ($("inputBox").value !== syncedText && !shouldHoldComposition())) {
        syncPending = false;
        scheduleLiveSync(false);
      } else if ($("inputBox").value === syncedText && $("inputBox").value.length > 0) {
        scheduleIdleClear();
      }
    }
  }

  // ---- Manual / Pause-Auto Mode ----
  function cancelAutoTimer() {
    clearTimeout(autoTimer);
    autoTimer = null;
    cancelAnimationFrame(rafId);
    rafId = null;
    $("countdownBar").style.width = "0%";
    if (!prefs.realtime) setSyncBadge("手动模式", "idle");
  }

  function scheduleAutoSend() {
    cancelAutoTimer();
    if (prefs.realtime || !prefs.autoSend) return;
    const text = $("inputBox").value;
    if (!text.trim()) return;
    if (isComposing) {
      setSyncBadge("语音输入中…", "busy");
      return;
    }

    countdownStart = performance.now();
    const delay = prefs.delayMs;

    const tick = (now) => {
      const elapsed = now - countdownStart;
      const pct = Math.min(100, (elapsed / delay) * 100);
      $("countdownBar").style.width = `${pct}%`;
      const left = Math.max(0, (delay - elapsed) / 1000);
      setSyncBadge(`${left.toFixed(1)}s 后自动发`, "busy");
      if (elapsed < delay && autoTimer !== null) {
        rafId = requestAnimationFrame(tick);
      }
    };

    autoTimer = setTimeout(() => {
      autoTimer = null;
      cancelAnimationFrame(rafId);
      $("countdownBar").style.width = "100%";
      sendCurrentText(true);
    }, delay);

    rafId = requestAnimationFrame(tick);
  }

  async function sendText(rawText, { clearInput = false, isAuto = false } = {}) {
    const text = rawText.replace(/\n+$/, "");
    if (!text.trim()) {
      if (!isAuto) showToast("先说点或输入点内容吧");
      return;
    }
    if (sendingManual) return;
    sendingManual = true;
    cancelAutoTimer();
    $("sendBtn").disabled = true;

    try {
      const res = await api("/api/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          append_enter: prefs.appendEnter,
          append_space: prefs.appendSpace,
          source: isAuto ? "mobile-auto" : "mobile",
        }),
      });
      if (clearInput) {
        const cur = $("inputBox").value;
        if (cur === rawText || cur.replace(/\n+$/, "") === text) {
          $("inputBox").value = "";
          syncedText = "";
          utteranceId = genUtteranceId();
        } else if (cur.startsWith(rawText)) {
          $("inputBox").value = cur.slice(rawText.length);
          syncedText = "";
          utteranceId = genUtteranceId();
        }
        updateCounter();
      }
      vibrate(18);
      showToast(`已输入到电脑 (${res.length || text.length} 字)`, "ok");
      loadHistory();
    } catch (err) {
      showToast(err.message || "发送失败", "err");
    } finally {
      sendingManual = false;
      $("sendBtn").disabled = false;
      if (clearInput) $("inputBox").focus();
      if ($("inputBox").value.trim() && !prefs.realtime && prefs.autoSend && !isComposing) {
        scheduleAutoSend();
      }
    }
  }

  function sendCurrentText(isAuto = false) {
    sendText($("inputBox").value, { clearInput: true, isAuto });
  }

  function clearBoxWithoutDeletingPc() {
    clearTimeout(liveDebounceTimer);
    liveDebounceTimer = null;
    cancelIdleClearTimer();
    cancelAutoTimer();
    $("inputBox").value = "";
    syncedText = "";
    utteranceId = genUtteranceId();
    composingData = "";
    updateCounter();
    setSyncBadge(prefs.realtime ? "已重置，可继续说" : "已清空", "ok");
    vibrate(10);
    $("inputBox").focus();
  }

  async function refreshConnection() {
    const pill = $("connStatus");
    try {
      const info = await api("/api/info");
      if (info.settings && typeof info.settings.terminal_mode === "boolean") {
        prefs.terminalMode = info.settings.terminal_mode;
        $("optTerminal").checked = prefs.terminalMode;
      }
      if (info.typer && info.typer.ready) {
        pill.className = "status-pill online";
        pill.innerHTML = '<span class="status-dot"></span>电脑就绪';
      } else {
        pill.className = "status-pill offline";
        pill.innerHTML = '<span class="status-dot"></span>仅剪贴板';
      }
    } catch {
      pill.className = "status-pill offline";
      pill.innerHTML = '<span class="status-dot"></span>未连电脑';
    }
  }

  async function loadHistory() {
    try {
      const data = await api("/api/history");
      const items = (data.history || []).slice(0, 18);
      const list = $("mHistoryList");
      const empty = $("mHistoryEmpty");
      list.innerHTML = "";
      empty.classList.toggle("hidden", items.length > 0);
      for (const it of items) {
        const row = document.createElement("div");
        row.className = "history-item";
        const span = document.createElement("span");
        span.className = "history-text";
        span.textContent = it.text;
        const time = document.createElement("span");
        time.className = "history-time";
        time.textContent = it.time;
        const resend = document.createElement("button");
        resend.type = "button";
        resend.className = "btn btn-sm";
        resend.textContent = "重发";
        resend.addEventListener("click", () => sendText(it.text, { clearInput: false }));
        row.append(span, time, resend);
        list.appendChild(row);
      }
    } catch {
      // ignore
    }
  }

  async function pressPcKey(key) {
    try {
      await api("/api/key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key }),
      });
      vibrate(12);
      showToast(`已发送按键：${key}`, "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  function toggleRealtime(nextVal) {
    prefs.realtime = nextVal;
    savePrefs();
    syncUiPrefs();
    if (nextVal) {
      // Treat whatever is already in the box as baseline so toggling on doesn't duplicate
      syncedText = $("inputBox").value;
      utteranceId = genUtteranceId();
      showToast("已开启实时自动同步", "ok");
    } else {
      showToast("已切换到手动发送模式");
    }
  }

  function bindEvents() {
    const box = $("inputBox");

    box.addEventListener("compositionstart", () => {
      isComposing = true;
      composingData = "";
      cancelIdleClearTimer();
      if (prefs.realtime) {
        if (prefs.skipPinyin) setSyncBadge("输入中…", "busy");
      } else {
        cancelAutoTimer();
        if (prefs.autoSend) setSyncBadge("语音输入中…", "busy");
      }
    });

    box.addEventListener("compositionupdate", (e) => {
      composingData = e.data || "";
      updateCounter();
      if (prefs.realtime) {
        scheduleLiveSync(false);
      }
    });

    box.addEventListener("compositionend", () => {
      isComposing = false;
      composingData = "";
      updateCounter();
      if (prefs.realtime) {
        // Use gentle debounce so rapid voice word commits batch cleanly before paste
        scheduleLiveSync(false);
      } else {
        scheduleAutoSend();
      }
    });

    box.addEventListener("input", (e) => {
      updateCounter();
      if (prefs.realtime) {
        // Flush immediately only on Enter/newline; debounce streaming speech so Sogou
        // finishes assembling words (e.g. "html", multi-char phrases) in fewer clean pastes.
        const flushNow =
          e.inputType === "insertLineBreak" || e.inputType === "insertParagraph";
        scheduleLiveSync(flushNow);
      } else {
        scheduleAutoSend();
      }
    });

    box.addEventListener("keydown", (e) => {
      if (!prefs.realtime && e.key === "Enter" && !e.shiftKey && !isComposing && prefs.enterSend) {
        e.preventDefault();
        sendCurrentText(false);
      }
    });

    // Keep soft keyboard alive on tap
    for (const el of [$("clearBtn"), $("newParagraphBtn"), $("sendBtn")]) {
      el.addEventListener("pointerdown", (e) => e.preventDefault());
    }

    $("clearBtn").addEventListener("click", clearBoxWithoutDeletingPc);
    $("newParagraphBtn").addEventListener("click", clearBoxWithoutDeletingPc);
    $("sendBtn").addEventListener("click", () => sendCurrentText(false));

    $("liveToggleBtn").addEventListener("click", () => toggleRealtime(!prefs.realtime));
    $("optRealtime").addEventListener("change", (e) => toggleRealtime(e.target.checked));
    $("optSkipPinyin").addEventListener("change", (e) => {
      prefs.skipPinyin = e.target.checked;
      savePrefs();
    });
    $("optAutoClear").addEventListener("change", (e) => {
      prefs.autoClear = e.target.checked;
      savePrefs();
      if (prefs.autoClear) {
        scheduleIdleClear();
      } else {
        cancelIdleClearTimer();
      }
    });
    $("optAllowDelete").addEventListener("change", (e) => {
      prefs.allowDelete = e.target.checked;
      savePrefs();
      showToast(
        prefs.allowDelete
          ? "已开启退格同步（单次最多自动退格 6 字）"
          : "已开启安全模式：清空/改写网页绝不删电脑文字"
      );
    });

    $("resendAllBtn").addEventListener("click", () => {
      const val = box.value;
      if (!val.trim()) return showToast("输入框为空");
      sendText(val, { clearInput: false });
      $("sheetBackdrop").classList.add("hidden");
    });

    $("resumeLiveBtn").addEventListener("click", () => {
      syncedText = box.value;
      utteranceId = genUtteranceId();
      setSyncBadge("基线已重置", "ok");
      showToast("已将当前文本设为已同步基线", "ok");
      $("sheetBackdrop").classList.add("hidden");
    });

    $("autoToggleBtn").addEventListener("click", () => {
      prefs.autoSend = !prefs.autoSend;
      savePrefs();
      syncUiPrefs();
      if (prefs.autoSend) {
        scheduleAutoSend();
        showToast(`已开启：停顿 ${formatDelayLabel(prefs.delayMs)}自动发送`);
      } else {
        cancelAutoTimer();
        showToast("已关闭自动发送");
      }
    });

    // Bottom sheet
    $("openSheetBtn").addEventListener("click", () => {
      loadHistory();
      $("sheetBackdrop").classList.remove("hidden");
    });
    $("closeSheetBtn").addEventListener("click", () => {
      $("sheetBackdrop").classList.add("hidden");
    });
    $("sheetBackdrop").addEventListener("click", (e) => {
      if (e.target === $("sheetBackdrop")) {
        $("sheetBackdrop").classList.add("hidden");
      }
    });

    for (const chip of $("delayChips").querySelectorAll(".chip")) {
      chip.addEventListener("click", () => {
        prefs.delayMs = Number(chip.dataset.ms);
        savePrefs();
        syncUiPrefs();
        if (!prefs.realtime && prefs.autoSend) scheduleAutoSend();
      });
    }

    $("optEnter").addEventListener("change", (e) => {
      prefs.appendEnter = e.target.checked;
      savePrefs();
    });
    $("optSpace").addEventListener("change", (e) => {
      prefs.appendSpace = e.target.checked;
      savePrefs();
    });
    $("optTerminal").addEventListener("change", async (e) => {
      prefs.terminalMode = e.target.checked;
      savePrefs();
      try {
        await api("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ terminal_mode: prefs.terminalMode }),
        });
        showToast(prefs.terminalMode ? "已切换：Ctrl+Shift+V（支持终端）" : "已切换：Ctrl+V（通用）", "ok");
      } catch (err) {
        showToast(err.message, "err");
      }
    });
    $("optEnterSend").addEventListener("change", (e) => {
      prefs.enterSend = e.target.checked;
      savePrefs();
    });

    for (const kb of document.querySelectorAll("[data-key]")) {
      kb.addEventListener("click", () => pressPcKey(kb.dataset.key));
    }
  }

  async function init() {
    syncUiPrefs();
    updateCounter();
    bindEvents();
    await refreshConnection();
    loadHistory();
    setInterval(refreshConnection, 10000);
    setTimeout(() => $("inputBox").focus(), 120);
  }

  init();
})();
