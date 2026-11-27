/*
 * 全站顶栏：AI 助手入口（2026-11-27 收口）。
 *
 * 自用系统不搞计费：积分徽章、流水抽屉、扣分文案已整体移除；
 * DeepSeek key 已配，助手真调后端、失败显式报错，与首页共用 assistant-ui.js。
 * 首页自己已有 #assistantBtn，这里不再注入重复按钮，避免两个抽屉互相打架。
 *
 * 由 nav.render_page 在服务端统一注入，各页 top 栏 HTML 不动。
 * 打印/详情页（report/pilot/answer）不注入本脚本。
 */
(function () {
  "use strict";

  // 只定义自己用的样式，不改任何既有样式规则。.drawer/.scrim/.no-print
  // 直接用 app.css 里已有的全局定义（打印时自动隐藏）。
  var STYLE_ID = "globalBarStyle";
  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = ".global-ai-btn{white-space:nowrap}";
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

    // 首页已有 #assistantBtn 与自己的抽屉，不重复注入第二个入口。
    if (document.getElementById("assistantBtn")) return;

    var ai = buildDrawer();
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ghost small global-ai-btn no-print";
    btn.id = "globalAiButton";
    btn.textContent = "AI 助手";
    btn.title = "基于系统真实数据回答";
    btn.addEventListener("click", ai.open);
    header.appendChild(btn);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
