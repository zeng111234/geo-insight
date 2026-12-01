/*
 * AI 助手对话 UI：全站唯一实现（首页 #assistantBtn 与顶栏全局按钮共用）。
 *
 * 边界（与后端 assistant_chat_service 一致）：
 * - 只展示后端基于系统真实数据快照返回的回答，前端不臆造、不本地编答案；
 * - 自用系统不搞计费：提问不扣分、不显示余额，失败显式标红说明原因；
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
  var PROMPT = "能查系统里任何真实数据，也能做低风险操作（改采样、导入问题、生成报告/草稿等）；" +
    "删除和发布会先给你确认卡。数字都来自工具查询，不编造。";

  // 工具步骤/确认卡的样式由本脚本自带注入——顶栏抽屉在其它页面也存在，
  // 不能依赖只有 index.html 才有的内联样式。
  var STYLE_ID = "assistantToolStyle";
  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent =
      ".asst-steps{list-style:none;margin:8px 0 0;padding:0;display:flex;flex-direction:column;gap:4px}" +
      ".asst-step{font-size:var(--fs-caption,12px);color:var(--muted,#6b7280);line-height:1.5}" +
      ".asst-step-tag{display:inline-block;padding:0 5px;border-radius:4px;" +
      "background:var(--panel-2,#f6f7fa);border:1px solid var(--border,#d8dde7);margin-right:4px}" +
      ".asst-step.need_confirmation .asst-step-tag{color:var(--amber-ink,#92400e);" +
      "border-color:var(--amber-line,#fcd34d);background:var(--amber-tint,#fffbeb)}" +
      ".asst-step.error .asst-step-tag{color:var(--red-ink,#b91c1c);border-color:var(--red-line,#fecaca)}" +
      ".asst-confirm{margin-top:10px;padding:10px 12px;border-radius:8px;" +
      "border:1px solid var(--amber-line,#fcd34d);background:var(--amber-tint,#fffbeb)}" +
      ".asst-confirm-title{font-size:var(--fs-meta,13px);font-weight:500;color:var(--amber-ink,#92400e)}" +
      ".asst-confirm-detail{font-size:var(--fs-caption,12px);color:var(--muted,#6b7280);margin-top:4px}";
    document.head.appendChild(style);
  }
  ensureStyle();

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

    function stepsHtml(steps) {
      if (!steps || !steps.length) return "";
      var items = steps.map(function (s) {
        var tag = s.status === "error" ? "失败" : s.status === "need_confirmation" ? "待确认"
          : s.status === "confirmed" ? "已确认" : "完成";
        return '<li class="asst-step ' + esc(s.status) + '">' +
          '<span class="asst-step-tag">' + tag + "</span> " + esc(s.summary || s.tool) + "</li>";
      }).join("");
      return '<ul class="asst-steps">' + items + "</ul>";
    }

    function confirmHtml(steps) {
      var pending = (steps || []).filter(function (s) {
        return s.status === "need_confirmation" && s.confirm_token;
      });
      if (!pending.length) return "";
      return pending.map(function (s, i) {
        return '<div class="asst-confirm" data-token="' + esc(s.confirm_token) + '"' +
          ' data-tool="' + esc(s.tool) + '" data-index="' + i + '">' +
          '<div class="asst-confirm-title">此操作不可撤销，确认执行？</div>' +
          '<div class="asst-confirm-detail">' + esc(s.summary || s.tool) + "</div>" +
          '<div class="row" style="margin-top:8px">' +
          '<button type="button" class="danger small" data-asst-confirm="yes">确认执行</button>' +
          '<button type="button" class="ghost small" data-asst-confirm="no">取消</button>' +
          "</div></div>";
      }).join("");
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
      var extra = m.role === "assistant"
        ? stepsHtml(m.steps) + confirmHtml(m.steps) : "";
      return '<div class="asst-msg ' + m.role + '"><div class="who">' + who +
        '</div><div class="text">' + body + "</div>" + extra + meta + "</div>";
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
        (busy ? "回答中…" : "发送") + "</button>" +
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
      // 确认卡的事件委托：容器只绑一次，render 重建 DOM 后按钮依然有效。
      if (!container.dataset.asstConfirmBound) {
        container.dataset.asstConfirmBound = "1";
        container.addEventListener("click", function (e) {
          var btn = e.target.closest("[data-asst-confirm]");
          if (!btn) return;
          var card = btn.closest(".asst-confirm");
          if (!card) return;
          var token = card.getAttribute("data-token");
          if (btn.getAttribute("data-asst-confirm") === "no") {
            messages.forEach(function (m) {
              if (!m.steps) return;
              m.steps = m.steps.filter(function (s) { return s.confirm_token !== token; });
            });
            messages.push({ role: "assistant", text: "已取消，没有执行该操作。" });
            render();
            return;
          }
          // 确认后立刻清掉所有同名确认卡，防重复点击执行两次。
          messages.forEach(function (m) {
            if (!m.steps) return;
            m.steps = m.steps.filter(function (s) { return s.confirm_token !== token; });
          });
          confirmAction(token, card.getAttribute("data-tool"));
        });
      }
    }

    async function call(body, stateText) {
      busy = true;
      render();
      var state = container.querySelector("#asstState");
      if (state) state.textContent = stateText;
      try {
        var data = await request("/assistant/ask", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body)
        });
        messages.push({
          role: "assistant", text: data.answer, steps: data.steps || [],
          meta: data.tool_rounds ? "调用工具 " + data.tool_rounds + " 次" : ""
        });
      } catch (e) {
        messages.push({ role: "error", text: e.message || "请求失败" });
      } finally {
        busy = false;
        render();
      }
    }

    async function send() {
      if (busy) return;
      var input = container.querySelector("#asstQuestion");
      var question = (input ? input.value : "").trim();
      if (!question) { notify("先写个问题", "warn"); return; }
      messages.push({ role: "user", text: question });
      if (input) input.value = "";
      await call(
        { question: question, tracker_id: trackerId },
        "正在查系统数据并回答…"
      );
    }

    async function confirmAction(token, tool) {
      if (busy || !token || !tool) return;
      messages.push({ role: "user", text: "确认执行：" + tool });
      await call(
        {
          question: "用户已确认执行 " + tool + "，请回报执行结果。",
          tracker_id: trackerId,
          confirm_token: token,
          confirmed_tool: tool
        },
        "正在执行确认的操作…"
      );
    }

    if (!opts.trackerId) loadTrackers(); else render();
    return {
      render: render,
      setTracker: function (id) {
        if (!id || id === trackerId) return;
        // 首页切换监控对象后必须同步助手的对象，否则回答仍基于旧对象快照。
        // 同时清空对话历史——旧回答属于另一个对象，留着会串味（2026-12-01 审查）。
        trackerId = id;
        messages = [];
        render();
      },
      destroy: function () { destroyed = true; }
    };
  }

  window.GEOAssistantUI = { create: create };
})();
