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
  let pttActive = false;
  let eventSource = null;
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

  // ---- Fixed Procedural Aurora Orb Canvas (No Audio Capture) ----
  const orb = {
    canvas: null,
    ctx: null,
    width: 0,
    height: 0,
    dpr: 1,
    rafId: null,
    lastTs: 0,
    phase: 0,
    energy: 0.22,
    targetEnergy: 0.22,
    scale: 0.92,
    scaleVel: 0,
    burst: 1,
    okFlash: 0,
    errFlash: 0,
    focused: false,
    reducedMotion: window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    resizeObserver: null,
    clearTimer: null,
  };

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function lerpRgb(a, b, t) {
    const u = clamp(t, 0, 1);
    return [
      Math.round(a[0] + (b[0] - a[0]) * u),
      Math.round(a[1] + (b[1] - a[1]) * u),
      Math.round(a[2] + (b[2] - a[2]) * u),
    ];
  }

  function rgba(rgb, alpha) {
    return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${clamp(alpha, 0, 1)})`;
  }

  function triggerOrbPulse(kind = "burst") {
    if (kind === "burst") {
      orb.burst = 0;
      orb.scaleVel = Math.max(orb.scaleVel, 1.35);
    } else if (kind === "ok") {
      orb.burst = 0;
      orb.okFlash = 1;
      orb.scaleVel = Math.max(orb.scaleVel, 1.6);
    } else if (kind === "err") {
      orb.errFlash = 1;
      orb.scaleVel = Math.min(orb.scaleVel, -0.9);
    }
  }

  function updateOrbTarget(state) {
    if (state === "busy") {
      orb.targetEnergy = 1.0;
    } else if (state === "ok") {
      orb.targetEnergy = orb.focused ? 0.42 : 0.26;
    } else if (state === "err") {
      orb.targetEnergy = 0.28;
    } else {
      orb.targetEnergy = orb.focused ? 0.34 : 0.18;
    }
  }

  function buildOrganicPath(ctx, cx, cy, radius, phase, morphAmount, samples = 56) {
    const pts = [];
    const tau = Math.PI * 2;
    for (let i = 0; i < samples; i++) {
      const theta = (tau * i) / samples;
      const wobble =
        0.58 * Math.sin(2.0 * theta + phase * 1.35) +
        0.34 * Math.sin(3.0 * theta - phase * 1.75 + 1.1) +
        0.08 * Math.sin(4.0 * theta + phase * 2.1 + 2.3);
      const r = radius * (1.0 + morphAmount * wobble);
      pts.push([cx + r * Math.cos(theta), cy + r * Math.sin(theta)]);
    }
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    const n = pts.length;
    for (let i = 0; i < n; i++) {
      const p0 = pts[(i - 1 + n) % n];
      const p1 = pts[i];
      const p2 = pts[(i + 1) % n];
      const p3 = pts[(i + 2) % n];
      const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
      const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
      const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
      const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
      ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, p2[0], p2[1]);
    }
    ctx.closePath();
  }

  function drawRoundedRect(ctx, x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr);
    ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  }

  function resizeOrbCanvas() {
    if (!orb.canvas || !orb.ctx) return;
    const rect = orb.canvas.parentElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    orb.width = rect.width;
    orb.height = rect.height;
    orb.dpr = dpr;
    const targetW = Math.round(rect.width * dpr);
    const targetH = Math.round(rect.height * dpr);
    if (orb.canvas.width !== targetW || orb.canvas.height !== targetH) {
      orb.canvas.width = targetW;
      orb.canvas.height = targetH;
    }
  }

  function renderOrbFrame(dt) {
    const ctx = orb.ctx;
    if (!ctx || orb.width <= 0 || orb.height <= 0) return;

    const motionScale = orb.reducedMotion ? 0.35 : 1.0;
    orb.energy += (orb.targetEnergy - orb.energy) * Math.min(1, dt * 5.2);
    orb.phase += dt * (1.25 + orb.energy * 1.45) * motionScale;

    if (orb.burst < 1) orb.burst = Math.min(1, orb.burst + dt * 1.45);
    if (orb.okFlash > 0) orb.okFlash = Math.max(0, orb.okFlash - dt * 1.85);
    if (orb.errFlash > 0) orb.errFlash = Math.max(0, orb.errFlash - dt * 1.65);

    const targetScale =
      (orb.focused ? 1.0 : 0.94) +
      orb.energy * 0.065 +
      (0.02 + orb.energy * 0.018) * Math.sin(orb.phase * 1.55);
    const acc = (targetScale - orb.scale) * 190 - orb.scaleVel * 17;
    orb.scaleVel += acc * dt;
    orb.scale = clamp(orb.scale + orb.scaleVel * dt, 0.4, 1.3);

    ctx.setTransform(orb.dpr, 0, 0, orb.dpr, 0, 0);
    ctx.clearRect(0, 0, orb.width, orb.height);

    const baseRadius = clamp(Math.min(orb.width * 0.22, orb.height * 0.195), 26, 72);
    const radius = baseRadius * orb.scale;
    const cx = orb.width * 0.5;
    const floatAmp = (orb.reducedMotion ? 1.2 : 3.5 + orb.energy * 1.8);
    const cy = orb.height * 0.48 - floatAmp * Math.sin(orb.phase * 1.12);

    const cyan = [56, 189, 248];
    const indigo = [99, 102, 241];
    const violet = [168, 85, 247];
    const rose = [244, 114, 182];
    const emerald = [52, 211, 153];
    const coral = [255, 92, 119];

    const mixA = 0.5 + 0.5 * Math.sin(orb.phase * 0.55);
    const mixB = 0.5 + 0.5 * Math.sin(orb.phase * 0.42 + 2.1);
    let accentMain = lerpRgb(cyan, violet, mixA);
    let accentWarm = lerpRgb(indigo, rose, mixB);
    if (orb.okFlash > 0.01) {
      accentMain = lerpRgb(accentMain, emerald, orb.okFlash * 0.55);
    }
    if (orb.errFlash > 0.01) {
      accentMain = lerpRgb(accentMain, coral, orb.errFlash * 0.72);
      accentWarm = lerpRgb(accentWarm, coral, orb.errFlash * 0.5);
    }

    // 1. Wide ambient halo glow
    const haloR = radius * (2.55 + 0.14 * Math.sin(orb.phase * 1.35) + orb.energy * 0.2);
    const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, haloR);
    halo.addColorStop(0.0, rgba(accentMain, 0.34 + orb.energy * 0.16));
    halo.addColorStop(0.38, rgba(accentWarm, 0.16 + orb.energy * 0.08));
    halo.addColorStop(0.72, rgba(indigo, 0.05));
    halo.addColorStop(1.0, rgba(indigo, 0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, haloR, 0, Math.PI * 2);
    ctx.fill();

    // 2. Ground contact reflection beneath the floating sphere
    const shadowY = cy + radius * 1.42;
    const shadowRx = radius * 1.18;
    const shadowRy = radius * 0.22;
    ctx.save();
    ctx.translate(cx, shadowY);
    ctx.scale(1, shadowRy / Math.max(1, shadowRx));
    const shGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, shadowRx);
    shGrad.addColorStop(0.0, "rgba(10, 12, 32, 0.42)");
    shGrad.addColorStop(0.45, rgba(accentMain, 0.22));
    shGrad.addColorStop(0.78, rgba(accentWarm, 0.08));
    shGrad.addColorStop(1.0, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = shGrad;
    ctx.beginPath();
    ctx.arc(0, 0, shadowRx, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // 3. Celebratory / activity burst ripple + staggered pulse rings
    if (orb.burst > 0 && orb.burst < 1) {
      const eased = 1 - Math.pow(1 - orb.burst, 3);
      const br = radius * (1.02 + eased * 1.55);
      const ba = 0.72 * Math.pow(1 - orb.burst, 1.55);
      const burstCol = orb.okFlash > 0.1 ? emerald : [186, 230, 253];
      ctx.strokeStyle = rgba(burstCol, ba);
      ctx.lineWidth = Math.max(1, 2.8 * (1 - eased));
      ctx.beginPath();
      ctx.arc(cx, cy, br, 0, Math.PI * 2);
      ctx.stroke();
    }

    const ringCount = 2;
    for (let i = 0; i < ringCount; i++) {
      const prog = ((orb.phase * (0.26 + orb.energy * 0.14)) + i * 0.5) % 1;
      const easedP = 1 - Math.pow(1 - prog, 2.2);
      const rr = radius * (1.06 + easedP * (1.02 + orb.energy * 0.25));
      const ra = (0.34 + orb.energy * 0.2) * Math.pow(1 - prog, 1.75);
      const rc = lerpRgb(cyan, rose, (prog + i * 0.35) % 1);
      ctx.strokeStyle = rgba(rc, ra);
      ctx.lineWidth = Math.max(0.8, 1.9 * (1 - prog * 0.65));
      ctx.beginPath();
      ctx.arc(cx, cy, rr, 0, Math.PI * 2);
      ctx.stroke();
    }

    // 4. Organic liquid aurora sphere body
    const morph = (orb.reducedMotion ? 0.01 : 0.022 + 0.01 * orb.energy + 0.006 * Math.sin(orb.phase * 1.3));
    buildOrganicPath(ctx, cx, cy, radius, orb.phase, morph, 56);

    ctx.strokeStyle = rgba(accentMain, 0.28 + orb.energy * 0.12);
    ctx.lineWidth = Math.max(2.5, radius * 0.11);
    ctx.stroke();

    ctx.save();
    buildOrganicPath(ctx, cx, cy, radius, orb.phase, morph, 56);
    ctx.clip();

    // Deep sapphire-indigo core
    const baseGrad = ctx.createRadialGradient(
      cx - radius * 0.2,
      cy - radius * 0.24,
      0,
      cx,
      cy,
      radius * 1.36
    );
    baseGrad.addColorStop(0.0, "rgba(42, 60, 158, 0.97)");
    baseGrad.addColorStop(0.52, "rgba(24, 24, 84, 0.98)");
    baseGrad.addColorStop(0.88, "rgba(14, 13, 46, 0.99)");
    baseGrad.addColorStop(1.0, "rgba(34, 20, 78, 0.99)");
    ctx.fillStyle = baseGrad;
    ctx.fillRect(cx - radius * 1.3, cy - radius * 1.3, radius * 2.6, radius * 2.6);

    // Swirling screen-blended aurora plasma blobs
    ctx.globalCompositeOperation = "screen";
    const blobs = [
      [1.10, 0.0, 0.85, 1.3, 0.50, 0.96, cyan, 0.86],
      [0.82, 2.2, 1.18, 0.4, 0.48, 0.92, orb.errFlash > 0.1 ? coral : rose, 0.80],
      [1.25, 4.1, 0.95, 3.0, 0.44, 0.88, violet, 0.76],
      [0.65, 1.1, 1.42, 4.8, 0.36, 0.66, orb.okFlash > 0.1 ? emerald : [125, 211, 252], 0.55],
    ];
    for (const [fx, px, fy, py, orbit, sizeMul, col, alpha] of blobs) {
      const bx = cx + radius * orbit * Math.cos(orb.phase * fx + px);
      const by = cy + radius * orbit * Math.sin(orb.phase * fy + py);
      const br = radius * sizeMul;
      const bg = ctx.createRadialGradient(bx, by, 0, bx, by, br);
      bg.addColorStop(0.0, rgba(col, alpha));
      bg.addColorStop(0.55, rgba(col, alpha * 0.42));
      bg.addColorStop(1.0, rgba(col, 0));
      ctx.fillStyle = bg;
      ctx.beginPath();
      ctx.arc(bx, by, br, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalCompositeOperation = "source-over";

    // Subtle cool inner depth pool behind the waveform bars
    const depthR = radius * 0.58;
    const depthG = ctx.createRadialGradient(cx, cy, 0, cx, cy, depthR);
    depthG.addColorStop(0.0, "rgba(15, 23, 62, 0.46)");
    depthG.addColorStop(0.65, "rgba(24, 24, 72, 0.18)");
    depthG.addColorStop(1.0, "rgba(24, 24, 72, 0)");
    ctx.fillStyle = depthG;
    ctx.beginPath();
    ctx.arc(cx, cy, depthR, 0, Math.PI * 2);
    ctx.fill();

    // Top-left liquid glass specular highlight
    ctx.save();
    ctx.translate(cx - radius * 0.28, cy - radius * 0.36);
    ctx.rotate((-34 * Math.PI) / 180);
    const hlRx = radius * 0.4;
    const hlRy = radius * 0.17;
    ctx.scale(1, hlRy / Math.max(1, hlRx));
    const hlGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, hlRx);
    hlGrad.addColorStop(0.0, "rgba(255, 255, 255, 0.66)");
    hlGrad.addColorStop(0.55, "rgba(224, 242, 254, 0.24)");
    hlGrad.addColorStop(1.0, "rgba(255, 255, 255, 0)");
    ctx.fillStyle = hlGrad;
    ctx.beginPath();
    ctx.arc(0, 0, hlRx, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Subtle bottom-right bounce reflection
    const brCx = cx + radius * 0.36;
    const brCy = cy + radius * 0.4;
    const brR = radius * 0.3;
    const brGrad = ctx.createRadialGradient(brCx, brCy, 0, brCx, brCy, brR);
    brGrad.addColorStop(0.0, "rgba(255, 228, 240, 0.34)");
    brGrad.addColorStop(1.0, "rgba(255, 228, 240, 0)");
    ctx.fillStyle = brGrad;
    ctx.beginPath();
    ctx.arc(brCx, brCy, brR, 0, Math.PI * 2);
    ctx.fill();

    ctx.restore(); // end sphere clip

    // 5. Rotating iridescent Fresnel rim shimmer
    buildOrganicPath(ctx, cx, cy, radius, orb.phase, morph, 56);
    if (typeof ctx.createConicGradient === "function") {
      const conic = ctx.createConicGradient((orb.phase * 1.25) % (Math.PI * 2), cx, cy);
      conic.addColorStop(0.0, "rgba(224, 242, 254, 0.93)");
      conic.addColorStop(0.22, rgba(cyan, 0.84));
      conic.addColorStop(0.48, rgba(indigo, 0.72));
      conic.addColorStop(0.72, rgba(orb.errFlash > 0.1 ? coral : rose, 0.88));
      conic.addColorStop(0.9, "rgba(255, 255, 255, 0.82)");
      conic.addColorStop(1.0, "rgba(224, 242, 254, 0.93)");
      ctx.strokeStyle = conic;
    } else {
      ctx.strokeStyle = rgba(accentMain, 0.85);
    }
    ctx.lineWidth = Math.max(1.2, radius * 0.054);
    ctx.stroke();

    // 6. Crisp inner 5-bar procedural voice waveform
    const barCount = 5;
    const barW = Math.max(2.4, radius * 0.098);
    const barGap = radius * 0.178;
    const startX = cx - ((barCount - 1) * barGap) / 2;
    const profile = [0.50, 0.84, 1.0, 0.84, 0.50];

    for (let i = 0; i < barCount; i++) {
      const bx = startX + i * barGap;
      const amp = 0.42 + orb.energy * 0.58;
      const wave =
        (0.44 + orb.energy * 0.16) +
        amp * 0.46 * Math.abs(Math.sin(orb.phase * (1.8 + orb.energy * 1.1) + i * 0.72)) *
        (0.78 + 0.22 * Math.sin(orb.phase * 1.1 - i * 0.5));
      const bh = Math.max(barW * 1.35, radius * 0.66 * profile[i] * wave);
      const rx = bx - barW / 2;
      const ry = cy - bh / 2;

      ctx.fillStyle = "rgba(15, 23, 42, 0.28)";
      drawRoundedRect(ctx, rx, ry + 1, barW, bh, barW / 2);
      ctx.fill();

      ctx.fillStyle = "rgba(186, 230, 253, 0.24)";
      drawRoundedRect(ctx, rx - 1.3, ry - 1.3, barW + 2.6, bh + 2.6, (barW + 2.6) / 2);
      ctx.fill();

      ctx.fillStyle = "rgba(255, 255, 255, 0.97)";
      drawRoundedRect(ctx, rx, ry, barW, bh, barW / 2);
      ctx.fill();
    }
  }

  function orbLoop(ts) {
    if (document.hidden || !computeShouldShowOrb()) {
      orb.rafId = null;
      return;
    }
    const dt = orb.lastTs ? clamp((ts - orb.lastTs) / 1000, 0.001, 0.05) : 1 / 60;
    orb.lastTs = ts;
    renderOrbFrame(dt);
    orb.rafId = requestAnimationFrame(orbLoop);
  }

  function startOrbLoop() {
    clearTimeout(orb.clearTimer);
    orb.clearTimer = null;
    if (orb.rafId !== null || document.hidden || !orb.ctx || !computeShouldShowOrb()) return;
    resizeOrbCanvas();
    orb.lastTs = 0;
    renderOrbFrame(1 / 60);
    orb.rafId = requestAnimationFrame(orbLoop);
  }

  function stopOrbLoop() {
    if (orb.rafId !== null) {
      cancelAnimationFrame(orb.rafId);
      orb.rafId = null;
    }
    orb.lastTs = 0;
    clearTimeout(orb.clearTimer);
    orb.clearTimer = setTimeout(() => {
      orb.clearTimer = null;
      if (!computeShouldShowOrb() && orb.ctx && orb.canvas) {
        orb.ctx.setTransform(1, 0, 0, 1, 0, 0);
        orb.ctx.clearRect(0, 0, orb.canvas.width, orb.canvas.height);
      }
    }, 260);
  }

  function initOrb() {
    const canvas = $("orbCanvas");
    if (!canvas) return;
    orb.canvas = canvas;
    orb.ctx = canvas.getContext("2d");
    resizeOrbCanvas();
    if (typeof ResizeObserver === "function") {
      orb.resizeObserver = new ResizeObserver(() => resizeOrbCanvas());
      orb.resizeObserver.observe(canvas.parentElement);
    } else {
      window.addEventListener("resize", resizeOrbCanvas);
    }
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        if (orb.rafId !== null) {
          cancelAnimationFrame(orb.rafId);
          orb.rafId = null;
        }
      } else if (computeShouldShowOrb()) {
        startOrbLoop();
      }
    });
    if (computeShouldShowOrb()) {
      startOrbLoop();
    }
  }

  function setSyncBadge(text, state = "idle") {
    const el = $("syncStateBadge");
    el.textContent = text;
    el.dataset.state = state;
    updateOrbTarget(state);
  }

  function computeShouldShowOrb() {
    return Boolean(pttActive);
  }

  function refreshOrbVisibility() {
    const card = $("composerCard");
    if (!card) return;
    const show = computeShouldShowOrb();
    const wasShowing = card.classList.contains("orb-showing");
    card.classList.toggle("orb-showing", show);
    if (show) {
      if (!wasShowing) {
        orb.energy = 0.85;
        orb.targetEnergy = 1.0;
        orb.scale = 0.62;
        orb.scaleVel = 2.2;
        triggerOrbPulse("burst");
      }
      startOrbLoop();
    } else {
      stopOrbLoop();
    }
  }

  function applyPttState(nextActive) {
    const active = Boolean(nextActive);
    const changed = active !== pttActive;
    pttActive = active;
    if (active) {
      cancelIdleClearTimer();
      updateOrbTarget("busy");
      if (changed) triggerOrbPulse("burst");
      refreshOrbVisibility();
      setSyncBadge("按住说话中…", "busy");
    } else {
      updateOrbTarget(syncInFlight ? "busy" : "ok");
      refreshOrbVisibility();
      if (changed && !syncInFlight) {
        const hasText = $("inputBox").value.length > 0;
        if (prefs.realtime) {
          setSyncBadge(hasText ? "已松开，同步文字" : "实时同步就绪", "ok");
        }
        scheduleIdleClear();
      }
    }
  }

  function connectEvents() {
    if (typeof EventSource !== "function") return;
    if (eventSource) {
      try {
        eventSource.close();
      } catch {
        // ignore
      }
    }
    try {
      eventSource = new EventSource("/api/events");
      eventSource.addEventListener("ptt_state", (ev) => {
        try {
          const data = JSON.parse(ev.data || "{}");
          applyPttState(Boolean(data.active));
        } catch {
          // ignore malformed payload
        }
      });
    } catch {
      // ignore; browser will retry or fallback to /api/info polling
    }
  }

  function syncUiPrefs() {
    refreshOrbVisibility();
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
    refreshOrbVisibility();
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
    if (pttActive) return;
    const val = $("inputBox").value;
    if (!val.length) return;
    if (isComposing || syncInFlight) return;
    // Never clear unsynced text before it has landed safely on the PC
    if (val !== syncedText) return;

    idleClearTimer = setTimeout(() => {
      idleClearTimer = null;
      if (!prefs.realtime || !prefs.autoClear) return;
      if (pttActive || isComposing || syncInFlight) return;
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
    refreshOrbVisibility();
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
        triggerOrbPulse("ok");
        setSyncBadge(res.corrected || res.revised ? "已同步纠错" : "已同步", "ok");
        scheduleIdleClear();
      } else {
        triggerOrbPulse("err");
        setSyncBadge("同步失败", "err");
        showToast(res.error || "同步失败", "err");
      }
    } catch (err) {
      triggerOrbPulse("err");
      setSyncBadge("同步失败", "err");
      showToast(err.message || "网络异常", "err");
    } finally {
      syncInFlight = false;
      refreshOrbVisibility();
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
      triggerOrbPulse("ok");
      showToast(`已输入到电脑 (${res.length || text.length} 字)`, "ok");
      loadHistory();
    } catch (err) {
      triggerOrbPulse("err");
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
      if (typeof info.ptt_active === "boolean" && info.ptt_active !== pttActive) {
        applyPttState(info.ptt_active);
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

    box.addEventListener("focus", () => {
      orb.focused = true;
      triggerOrbPulse("burst");
      updateOrbTarget($("syncStateBadge").dataset.state || "idle");
    });

    box.addEventListener("blur", () => {
      orb.focused = false;
      updateOrbTarget($("syncStateBadge").dataset.state || "idle");
    });

    box.addEventListener("compositionstart", () => {
      isComposing = true;
      composingData = "";
      cancelIdleClearTimer();
      triggerOrbPulse("burst");
      updateOrbTarget("busy");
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
    initOrb();
    connectEvents();
    bindEvents();
    await refreshConnection();
    loadHistory();
    setInterval(refreshConnection, 10000);
    setTimeout(() => $("inputBox").focus(), 120);
  }

  init();
})();
