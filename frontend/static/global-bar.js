/*
 * 全站顶栏：真实积分徽章 + AI 助手入口（2026-11-27 收口）。
 *
 * 诚实边界：余额只从 /v1/credits 真账本读，失败显示「—」不编数字；
 * AI 助手不再是「需 key 未接入」的空壳——DeepSeek key 已配，对话真调后端，
 * 与首页共用 assistant-ui.js 单一实现，明码每次扣 3 分，失败显式报错。
 * 首页自己已有 #assistantBtn，这里不再注入重复按钮，避免两个抽屉互相打架。
 *
 * 由 nav.render_page 在服务端统一注入，各页 top 栏 HTML 不动。
 * 打印/详情页（report/pilot/answer）不注入本脚本。
 */
(function () {
  "use strict";

  var API = location.protocol === "file:"
    ? "http://127.0.0.1:8123/v1"
    : "/v1";

  // 只定义自己用的两个类，不改任何既有样式规则。.drawer/.scrim/.no-print
  // 直接用 app.css 里已有的全局定义（打印时自动隐藏）。
  var STYLE_ID = "globalBarStyle";
  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent =
      ".global-credit-badge{border:1px solid var(--border,#d8dde7);background:var(--panel-2,#f6f7fa);" +
      "border-radius:999px;padding:3px 10px;font-size:var(--fs-label,12px);color:var(--muted,#6b7280);" +
      "white-space:nowrap;cursor:pointer;user-select:none}" +
      ".global-credit-badge b{color:var(--accent-ink,#334155);font-variant-numeric:tabular-nums}" +
      ".global-credit-badge:hover{border-color:var(--accent,#2563eb)}" +
      ".global-ai-btn{white-space:nowrap}";
    document.head.appendChild(style);
  }

  function buildDrawer() {
    // 独立 ID：index.html 已有 #drawer / #scrim，不能撞；只复用 class。
    var scrim = document.createElement("div");
    scrim.className = "scrim";
    scrim.id = "aiScrim";

    var drawer = document.createElement("aside");
    drawer.className = "drawer";
    drawer.id = "aiDrawer";
    drawer.setAttribute("aria-hidden", "true");
    drawer.innerHTML =
      '<header><div><h3>AI 助手</h3><div class="sub">真实数据快照 · DeepSeek</div></div>' +
      '<span class="spacer"></span>' +
      '<button type="button" class="ghost small" id="aiDrawerClose">关闭</button></header>' +
      '<div class="drawer-body" id="aiAssistantBody"></div>';
    document.body.appendChild(scrim);
    document.body.appendChild(drawer);

    function close() {
      drawer.classList.remove("show");
      drawer.setAttribute("aria-hidden", "true");
      scrim.classList.remove("show");
    }
    scrim.addEventListener("click", close);
    drawer.querySelector("#aiDrawerClose").addEventListener("click", close);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && drawer.classList.contains("show")) close();
    });
    var ui = null;
    return {
      open: function () {
        drawer.classList.add("show");
        drawer.setAttribute("aria-hidden", "false");
        scrim.classList.add("show");
        // 共享 UI 由导航在 global-bar.js 之前注入；缺失时显式报错，不造空壳。
        if (!window.GEOAssistantUI) {
          document.getElementById("aiAssistantBody").innerHTML =
            '<div class="notice error">助手脚本未加载，请刷新页面重试。</div>';
          return;
        }
        if (!ui) {
          ui = window.GEOAssistantUI.create({
            container: document.getElementById("aiAssistantBody"),
            notify: function (msg) { window.alert(msg); }
          });
        } else {
          ui.render();
        }
      }
    };
  }

  function boot() {
    var header = document.querySelector("header.top");
    if (!header) return; // login.html 走 render_login，本来就不到这里
    ensureStyle();

    // studio.html 已有真实徽章（#creditBadge），不重复追加，避免重复 ID。
    if (!document.getElementById("creditBadge")) {
      var badge = document.createElement("span");
      badge.className = "global-credit-badge no-print";
      badge.id = "globalCreditBadge";
      badge.title = "查看积分流水（真实账本）";
      badge.innerHTML = '积分 <b id="globalCreditBalance">—</b>';
      header.appendChild(badge);

      // 徽章点开流水：只读取 /v1/credits，不做任何写操作。
      badge.addEventListener("click", async function () {
        try {
          var res = await fetch(API + "/credits");
          if (!res.ok) throw new Error("HTTP " + res.status);
          var d = await res.json();
          var lines = (d.entries || []).map(function (e) {
            return '<li>' + (e.delta > 0 ? "+" : "") + e.delta + " 分 · " +
              (e.reason || "") + "</li>";
          }).join("");
          var box = document.getElementById("globalCreditEntries");
          if (!box) {
            box = document.createElement("aside");
            box.className = "drawer";
            box.id = "globalCreditEntries";
            box.setAttribute("aria-hidden", "true");
            box.innerHTML = '<header><div><h3>积分流水</h3>' +
              '<div class="sub">账本是真的，定价是假的</div></div><span class="spacer"></span>' +
              '<button type="button" class="ghost small" id="globalCreditClose">关闭</button></header>' +
              '<div class="drawer-body"><ul id="globalCreditList"></ul></div>';
            document.body.appendChild(box);
            document.getElementById("globalCreditClose").addEventListener("click", function () {
              box.classList.remove("show");
              box.setAttribute("aria-hidden", "true");
            });
          }
          document.getElementById("globalCreditList").innerHTML = lines || "<li>暂无流水</li>";
          box.classList.add("show");
          box.setAttribute("aria-hidden", "false");
        } catch (e) {
          window.alert("积分读取失败：" + e.message);
        }
      });

      // 余额只从真账本读，失败降级为「—」，绝不写死数字。
      fetch(API + "/credits")
        .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
        .then(function (d) {
          document.getElementById("globalCreditBalance").textContent = d.balance + " 分";
        })
        .catch(function () {
          document.getElementById("globalCreditBalance").textContent = "—";
        });
    }

    // 助手回答后后端已落账，这里只更新显示，不重算余额。
    // 工作室等页面自带 #creditBalance，其余页面用全局徽章；两者都要能刷新。
    document.addEventListener("geo:credits-changed", function (e) {
      var balance = (e.detail || {}).balance;
      if (typeof balance !== "number") return;
      var el = document.getElementById("creditBalance") || document.getElementById("globalCreditBalance");
      if (el) el.textContent = balance + " 分";
    });

    // 首页已有 #assistantBtn 与自己的抽屉，不重复注入第二个入口。
    if (document.getElementById("assistantBtn")) return;

    var ai = buildDrawer();
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ghost small global-ai-btn no-print";
    btn.id = "globalAiButton";
    btn.textContent = "AI 助手";
    btn.title = "基于系统真实数据回答（每次扣 3 分）";
    btn.addEventListener("click", ai.open);
    header.appendChild(btn);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
