(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  let info = null;
  let selectedIp = "";
  let history = [];
  let toastTimer = null;

  function showToast(msg, kind = "") {
    const el = $("toastEl");
    el.textContent = msg;
    el.className = `toast ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  function renderQr() {
    if (!info) return;
    const chosen = info.interfaces.find((i) => i.ip === selectedIp) || info.interfaces[0];
    if (!chosen) return;
    selectedIp = chosen.ip;
    $("ifaceLabel").textContent = chosen.label;
    $("urlBox").textContent = chosen.mobile_url;
    $("qrImg").src = `/api/qr?url=${encodeURIComponent(chosen.mobile_url)}&t=${Date.now()}`;
  }

  function syncSettingsUi(s) {
    if (!s) return;
    $("setTerminal").checked = Boolean(s.terminal_mode);
    $("setEnter").checked = Boolean(s.append_enter);
    $("setSpace").checked = Boolean(s.append_space);
    $("setRestore").checked = Boolean(s.restore_clipboard);
    $("setClipOnly").checked = Boolean(s.clipboard_only);
    $("setAllowDelete").checked = Boolean(s.allow_delete);
  }

  function renderBackendStatus(t) {
    const pill = $("backendStatus");
    if (t && t.ready) {
      pill.className = "status-pill online";
      pill.innerHTML = `<span class="status-dot"></span>光标输入就绪 (${t.backend})`;
    } else {
      pill.className = "status-pill offline";
      pill.innerHTML = `<span class="status-dot"></span>后端异常 (${(t && t.backend) || "none"})`;
    }
    const parts = [];
    if (t) {
      parts.push(`桌面：${t.desktop || "未知"} (${t.wayland ? "Wayland" : "X11"})`);
      parts.push(`剪贴板：${t.clipboard || "不可用"}`);
      parts.push(`虚拟键盘：${t.uinput ? "evdev UInput 已就绪" : "回退 XTest"}`);
      if (t.uinput_error) parts.push(`UInput 提示：${t.uinput_error}`);
    }
    $("backendDetail").textContent = parts.join(" · ");
  }

  function renderHistory() {
    const list = $("histList");
    const empty = $("histEmpty");
    $("histCount").textContent = String(history.length);
    list.innerHTML = "";
    empty.classList.toggle("hidden", history.length > 0);

    for (const item of history) {
      const card = document.createElement("div");
      card.className = `feed-item ${item.ok ? "" : "fail"}`;

      const txt = document.createElement("div");
      txt.className = "feed-text";
      txt.textContent = item.text;

      const meta = document.createElement("div");
      meta.className = "feed-meta";

      const left = document.createElement("span");
      const delInfo = item.deleted ? `修正 -${item.deleted} · ` : "";
      const statusText = item.ok ? `${delInfo}已输入 (${item.method || "ok"})` : `失败：${item.error}`;
      left.textContent = `${item.time} · ${item.length} 字 · ${statusText}`;

      const actions = document.createElement("div");
      actions.className = "feed-actions";

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "btn btn-sm";
      copyBtn.textContent = "复制";
      copyBtn.addEventListener("click", async () => {
        await navigator.clipboard.writeText(item.text);
        showToast("已复制到剪贴板", "ok");
      });

      const retypeBtn = document.createElement("button");
      retypeBtn.type = "button";
      retypeBtn.className = "btn btn-sm";
      retypeBtn.textContent = "3秒后重输";
      retypeBtn.addEventListener("click", async () => {
        showToast("请把光标放到目标位置，3 秒后输入…");
        try {
          await api("/api/send", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text: item.text, delay_sec: 3, source: "desktop-retype" }),
          });
          showToast("已重新输入到光标", "ok");
        } catch (err) {
          showToast(err.message, "err");
        }
      });

      actions.append(copyBtn, retypeBtn);
      meta.append(left, actions);
      card.append(txt, meta);
      list.appendChild(card);
    }
  }

  async function saveSetting(patch) {
    try {
      const res = await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      syncSettingsUi(res.settings);
      showToast("默认设置已更新", "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  function connectSse() {
    const es = new EventSource("/api/events");
    es.addEventListener("text_sent", (ev) => {
      const data = JSON.parse(ev.data || "{}");
      if (data.entry) {
        history.unshift(data.entry);
        if (history.length > 120) history.pop();
        renderHistory();
      }
    });
    es.addEventListener("settings_updated", (ev) => {
      const data = JSON.parse(ev.data || "{}");
      syncSettingsUi(data.settings);
    });
    es.addEventListener("history_cleared", () => {
      history = [];
      renderHistory();
    });
  }

  async function init() {
    info = await api("/api/info");
    selectedIp = info.default_ip;
    const sel = $("ifaceSelect");
    sel.innerHTML = "";
    for (const iface of info.interfaces) {
      const opt = document.createElement("option");
      opt.value = iface.ip;
      opt.textContent = `${iface.label} · ${iface.ip}`;
      sel.appendChild(opt);
    }
    sel.value = selectedIp;
    renderQr();
    renderBackendStatus(info.typer);
    syncSettingsUi(info.settings);

    const histData = await api("/api/history");
    history = histData.history || [];
    renderHistory();

    sel.addEventListener("change", (e) => {
      selectedIp = e.target.value;
      renderQr();
    });

    $("copyUrlBtn").addEventListener("click", async () => {
      await navigator.clipboard.writeText($("urlBox").textContent);
      showToast("手机网页地址已复制", "ok");
    });

    $("setTerminal").addEventListener("change", (e) =>
      saveSetting({ terminal_mode: e.target.checked })
    );
    $("setEnter").addEventListener("change", (e) =>
      saveSetting({ append_enter: e.target.checked })
    );
    $("setSpace").addEventListener("change", (e) =>
      saveSetting({ append_space: e.target.checked })
    );
    $("setRestore").addEventListener("change", (e) =>
      saveSetting({ restore_clipboard: e.target.checked })
    );
    $("setClipOnly").addEventListener("change", (e) =>
      saveSetting({ clipboard_only: e.target.checked })
    );
    $("setAllowDelete").addEventListener("change", (e) =>
      saveSetting({ allow_delete: e.target.checked })
    );

    $("testSendBtn").addEventListener("click", async () => {
      const text = $("testTextInput").value.trim();
      if (!text) return showToast("请输入测试文字");
      $("testSendBtn").disabled = true;
      let left = 3;
      $("testSendBtn").textContent = `${left} 秒后输入…`;
      const timer = setInterval(() => {
        left--;
        if (left > 0) $("testSendBtn").textContent = `${left} 秒后输入…`;
      }, 1000);
      try {
        await api("/api/send", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text, delay_sec: 3, source: "desktop-test" }),
        });
        showToast("已发送到当前光标！", "ok");
      } catch (err) {
        showToast(err.message, "err");
      } finally {
        clearInterval(timer);
        $("testSendBtn").disabled = false;
        $("testSendBtn").textContent = "3 秒后输入到光标";
      }
    });

    $("clearHistBtn").addEventListener("click", async () => {
      await api("/api/history/clear", { method: "POST" });
      history = [];
      renderHistory();
      showToast("记录已清空");
    });

    connectSse();
  }

  init().catch((err) => showToast(err.message, "err"));
})();
