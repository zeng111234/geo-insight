/* 公共轻量 markdown 渲染：把 LLM/采集回答里的标记转成可读 HTML。
 *
 * 首页 AI 助手(index.html)和答案详情页(answer.html)共用这一份，避免两处重复维护、
 * 改一处漏一处。uby 历史：先只在 index.html 内联实现，后来发现 answer.html 的
 * 30 条真实采集答案同样满是 #/** 标记、原样显示影响观感，故抽出公共文件。
 *
 * 安全：先整体 esc 转义（任何 <script> 都变成文本），再只在转义后的文本上替换
 * 有限标记，绝不让模型输出直接进 innerHTML 形成 XSS。
 * 诚实：只改显示排版，不改原文内容——标题保留文字、加粗保留内容、列表保留条目；
 * 不认识的标记原样显示，宁可少渲染也不瞎解释模型的回答。真实采集证据仍可从
 * 原始 raw 文件核验。
 */
(function (global) {
  "use strict";

  var esc = function (v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };

  // LLM（尤其 DeepSeek）常输出 markdown 表格，且流式输出会把一行拆成多个物理行：
  // 表头 | a | b | c |，分隔行 | :--- | :--- | :--- |，随后每行数据被拆成 1~3 个
  // 物理片段、末尾还有孤立的 " |"。按 cell 出现顺序依次填入 N 列即可重组。
  // 实测 12 条公司数据全部正确归位。只重组显示，不改 cell 原文。
  function splitCells(line) {
    var s = line.trim();
    if (s.charAt(0) === "|") s = s.slice(1);
    if (s.charAt(s.length - 1) === "|") s = s.slice(0, -1);
    return s.split("|").map(function (x) { return x.trim(); });
  }
  function isSepLine(line) {
    var cells = splitCells(line);
    return cells.length > 0 && cells.every(function (c) { return /^:?-{3,}:?$/.test(c); });
  }
  // 流式输出常把句子的句号单独换行，形成 "。 | 广州" 这种残行——第一个 cell 是
  // 上一句的标点残片，不是表格内容，丢掉；后面的 cell 才是真实数据列。
  function junkCell(c) {
    return c === "" || /^[。，、；：！？,.!?;:)\]]+$/.test(c);
  }
  var BOLD_RE = /\*\*(.+?)\*\*/g;
  function inlineBold(s) { return s.replace(BOLD_RE, "<strong>$1</strong>"); }

  function renderMd(text) {
    var out = esc(text);
    // 行内码先抽成占位，避免里面的 ** / * 被后面的规则误伤。
    var codes = [];
    out = out.replace(/`([^`]+)`/g, function (_, code) {
      codes.push("<code>" + code + "</code>");
      return "\u0000" + (codes.length - 1) + "\u0000";
    });
    var lines = out.split("\n");
    var html = [], inList = false;
    function closeList() { if (inList) { html.push("</ul>"); inList = false; } }
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i];
      // 表格块：当前行是表头（含 ≥2 个 |）且下一行是分隔行。整体消费。
      if (/^\s*\|/.test(line) && i + 1 < lines.length && isSepLine(lines[i + 1])) {
        closeList();
        var header = splitCells(line);
        var n = header.length;
        var j = i + 2; // 跳过表头+分隔行
        var rows = [], cur = [];
        // 数据行：以 | 开头，或以标点残片开头紧跟 |（句号被换行拆出的 "。 | 广州"）。
        // 其它正文行（即使偶尔含 | 字符）一律结束表格，避免误吞正文。
        function isTableDataLine(s) {
          return /^\s*\|/.test(s) || /^\s*[。，、；：！？,.!?;:)\]]+\s*\|/.test(s);
        }
        for (; j < lines.length && isTableDataLine(lines[j]); j++) {
          var cells = splitCells(lines[j]);
          for (var ci = 0; ci < cells.length; ci++) {
            var v = cells[ci];
            if (junkCell(v)) continue; // 空 cell / 标点残片忽略
            cur.push(v);
            if (cur.length === n) { rows.push(cur); cur = []; }
          }
        }
        html.push('<table class="md-table"><thead><tr>' +
          header.map(function (c) { return "<th>" + inlineBold(c) + "</th>"; }).join("") +
          "</tr></thead><tbody>" +
          rows.map(function (row) {
            return "<tr>" + row.map(function (c) { return "<td>" + inlineBold(c) + "</td>"; }).join("") + "</tr>";
          }).join("") + "</tbody></table>");
        i = j - 1; // 外层 for 会 +1
        continue;
      }
      var h = line.match(/^(#{1,6})\s+(.*)$/);
      var li = line.match(/^\s*[-*]\s+(.*)$/);
      var ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (h) {
        closeList();
        html.push("<h4>" + h[2].replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>") + "</h4>");
      } else if (li) {
        if (!inList) { html.push("<ul>"); inList = true; }
        html.push("<li>" + li[1].replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>") + "</li>");
      } else if (ol) {
        if (!inList) { html.push("<ul class='md-ol'>"); inList = true; }
        html.push("<li>" + ol[1].replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>") + "</li>");
      } else if (line.trim() === "") {
        closeList();
      } else if (junkCell(line.trim())) {
        // 流式输出把句号单独换行成独立行（"。"），是上一句的残片不是新段落。
        // 跳过且不 closeList——列表项之间的句号残片不应把 <ul> 切断。
      } else {
        closeList();
        html.push("<div>" + line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>") + "</div>");
      }
    }
    closeList();
    var result = html.join("");
    result = result.replace(/\u0000(\d+)\u0000/g, function (_, idx) { return codes[Number(idx)]; });
    return '<div class="md-body">' + result + "</div>";
  }

  // 引用链接：demo 种子数据用 RFC 2606 保留域名（*.example.com / example-news.com）
  // 做占位，这些地址没有真实页面、点了必然打不开。展示层诚实标注为「示例」，
  // 不再给出会误导的「打开」链接；真实采集的引用照常可点。
  // 判定只认 example 系域名——实测 481 条真采集引用无一命中，不会误伤。
  function isExampleCitationUrl(url) {
    var s = String(url == null ? "" : url);
    var m = s.match(/^https?:\/\/([^\/?#]+)/i);
    if (!m) return false;
    var host = m[1].split(":")[0].toLowerCase();
    // 涵盖 example.com/net/org 及其任意子域，以及 example-news.com 这类连字符占位域名。
    return /(^|\.)example\.(com|net|org)$/.test(host) ||
      /^example-[\w-]+\.(com|net|org)$/.test(host);
  }

  // 返回安全的引用链接 HTML。label 传显示文字，示例链接渲染成不可点的标注。
  function citationLinkHtml(url, label, opts) {
    var text = esc(label || url || "");
    if (isExampleCitationUrl(url)) {
      var tip = "演示数据：这是占位示例地址，无真实页面";
      return '<span class="cite-mock" title="' + esc(tip) + '">' + text +
        '<span class="cite-mock-tag">示例</span></span>';
    }
    var o = opts || {};
    return '<a href="' + esc(url || "") + '" target="_blank" rel="' +
      esc(o.rel || "noreferrer") + '">' + text + "</a>";
  }

  global.renderMd = renderMd;
  global.renderMdEsc = esc;
  global.isExampleCitationUrl = isExampleCitationUrl;
  global.citationLinkHtml = citationLinkHtml;
})(typeof window !== "undefined" ? window : globalThis);
