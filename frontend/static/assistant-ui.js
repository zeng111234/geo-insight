/*
 * AI 助手对话 UI：全站唯一实现（首页 #assistantBtn 与顶栏全局按钮共用）。
 *
 * 边界（与后端 assistant_chat_service 一致）：
 * - 只展示后端基于系统真实数据快照返回的回答，前端不臆造、不本地编答案；
 * - 每次提问明码扣 3 分，失败显式标红并说明原因（后端失败会冲正）；
 * - 头像只从 model-logos.js 单一数据源取 DeepSeek 官方 logo，不内联路径；
 * - 写请求带 CSRF 双提交 token，与 app.js 口径一致（没引入 app.js 的页面也能用）。
 *
 * 用法：window.GEOAssistantUI.create({ container, trackerId, notify })
 * 返回 { render, destroy }。DOM id/class 与既有首页助手保持一致，E2E 沿用。
 */
(function () {
  "use strict";

  var API = location.protocol === "file:"
    ? "http://127.0.0.1:8123/v1"
    : "/v1";
  var COST = 3;
  var PROMPT = "回答基于当前监控对象的真实数据快照，由 DeepSeek 实时生成；" +
    "每次提问扣 3 分（余额 = 积分流水求和，可点右上积分徽章查看）。数据不足时助手会直说，不会编造。";

  function esc(v) {
    return String(v === null || v === undefined ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function csrfToken() {
    var m = document.cookie.match(/(?:^|;\s*)geo_csrf=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }
  async function request(path, options) {
    var opts = options || {};
    if (opts.method && opts.method !== "GET") {
      opts.headers = Object.assign({}, opts.headers, { "X-CSRF-Token": csrfToken() });
    }
    var res = await fetch(API + path, opts);
    var body = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      var e = new Error(body.message || ("HTTP " + res.status));
      e.code = body.code; e.status = res.status;
      throw e;
    }
    return body;
  }
  function renderBody(text) {
    // markdown.js 由导航统一注入；没有时降级为转义纯文本，绝不 innerHTML 用户输入。
    return (typeof window.renderMd === "function")
      ? window.renderMd(text)
      : esc(text).replace(/\n/g, "<br>");
  }
  function logo() {
    return (window.UIModelLogos && window.UIModelLogos.LOGO && window.UIModelLogos.LOGO.deepseek) || "";
  }

  function create(options) {
    var opts = options || {};
    var container = opts.container;
    if (!container) throw new Error("AI 助手缺少挂载容器");

    var notify = opts.notify || function () {};
    var messages = [];
    var busy = false;
    var trackers = [];
    var trackerId = opts.trackerId || "";
    var destroyed = false;

    function pickTracker() {
      if (trackerId) return;
      var fromUrl = new URLSearchParams(location.search).get("tracker");
      if (fromUrl) { trackerId = fromUrl; return; }
      if (trackers.length) trackerId = trackers[0].id;
    }

    async function loadTrackers() {
      try {
        var data = await request("/trackers");
        trackers = (data.items || []).map(function (t) {
          return { id: t.id, name: t.name || t.brand_name || t.id };
        });
      } catch (e) {
        // 列表读不到不算致命：传入的 tracker（如首页当前对象）仍可用。
        trackers = [];
      }
      pickTracker();
      render();
    }

    function messageHtml(m) {
      if (m.role === "error") {
        return '<div class="asst-msg error"><div class="who">请求失败</div>' +
          '<div class="text">' + esc(m.text) + "</div></div>";
      }
      var meta = m.meta ? '<div class="meta">' + esc(m.meta) + "</div>" : "";
      var body = m.role === "assistant" ? renderBody(m.text) : esc(m.text);
      var who = m.role === "user"
        ? "你"
        : '<span class="asst-av">' + logo() + "</span> AI 助手 · DeepSeek";
      return '<div class="asst-msg ' + m.role + '"><div class="who">' + who +
        '</div><div class="text">' + body + "</div>" + meta + "</div>";
    }

    function render() {
      if (destroyed) return;
      var msgs = messages.length
        ? messages.map(messageHtml).join("")
        : '<div class="empty">还没有对话。试着问「这期提及率怎么样？」</div>';
      var options = trackers.map(function (t) {
        return '<option value="' + esc(t.id) + '"' + (t.id === trackerId ? " selected" : "") + ">" +
          esc(t.name) + "</option>";
      }).join("");
      var trackerRow = trackers.length
        ? '<label class="muted" style="font-size:var(--fs-caption)">监控对象 ' +
          '<select id="asstTracker" style="max-width:100%">' + options + "</select></label>"
        : '<span class="muted" style="font-size:var(--fs-caption)">' +
          (trackerId ? "当前监控对象 " + esc(trackerId) : "没有可用监控对象") + "</span>";
      container.innerHTML =
        '<div class="notice" style="margin:0 0 10px">' + PROMPT + "</div>" +
        '<div class="row" style="margin:0 0 8px">' + trackerRow + "</div>" +
        '<div id="asstLog" class="asst-log">' + msgs + "</div>" +
        '<div class="asst-input">' +
        '<textarea id="asstQuestion" rows="3" placeholder="例：这期提及率怎么样？哪些问题没被提到？"></textarea>' +
        '<div class="row" style="margin-top:6px">' +
        '<button class="primary" id="asstSend"' + (busy ? " disabled" : "") + ">" +
        (busy ? "回答中…" : "发送（扣 3 分）") + "</button>" +
        '<span class="muted" id="asstState" style="font-size:var(--fs-caption)"></span>' +
        "</div></div>";
      var log = container.querySelector("#asstLog");
      if (log) log.scrollTop = log.scrollHeight;
      var select = container.querySelector("#asstTracker");
      if (select) {
        select.addEventListener("change", function () { trackerId = select.value; });
      }
      var input = container.querySelector("#asstQuestion");
      if (input) {
        input.addEventListener("keydown", function (e) {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); }
        });
      }
      var button = container.querySelector("#asstSend");
      if (button && !busy) button.addEventListener("click", send);
    }

    async function send() {
      if (busy) return;
      var input = container.querySelector("#asstQuestion");
      var question = (input ? input.value : "").trim();
      if (!question) { notify("先写个问题", "warn"); return; }
      if (!trackerId) { notify("先选一个监控对象", "warn"); return; }
      busy = true;
      messages.push({ role: "user", text: question });
      input.value = "";
      render();
      var state = container.querySelector("#asstState");
      if (state) state.textContent = "正在基于真实数据回答…";
      try {
        var data = await request("/assistant/ask", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question: question, tracker_id: trackerId })
        });
        messages.push({
          role: "assistant", text: data.answer,
          meta: "扣 " + data.cost + " 分 · 余额 " + data.balance + " 分" +
            (data.snapshot_period
              ? " · 数据区间 " + data.snapshot_period.from + "～" + data.snapshot_period.to
              : "")
        });
        // 顶栏余额徽章监听此事件刷新，不重复读账本逻辑。
        document.dispatchEvent(new CustomEvent("geo:credits-changed", { detail: { balance: data.balance } }));
      } catch (e) {
        messages.push({ role: "error", text: e.message || "请求失败" });
      } finally {
        busy = false;
        render();
      }
    }

    if (!opts.trackerId) loadTrackers(); else render();
    return {
      render: render,
      destroy: function () { destroyed = true; }
    };
  }

  window.GEOAssistantUI = { create: create, COST: COST };
})();
