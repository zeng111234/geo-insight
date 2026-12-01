"""界面契约：修复过的响应式缺陷不能再悄悄退回去。

CSS 断点不会被 python 单元测试执行，但「窄屏阶段条退化成 6 行纵列」
这种回退在截图里要等到下一轮体检才发现。这里把已经确定的布局决策
写成源码契约：断点在、网格列数对、纵列规则不在。
"""

import unittest

from geo.settings import PROJECT_ROOT

STUDIO = PROJECT_ROOT / "frontend" / "static" / "studio.html"
MONITOR = PROJECT_ROOT / "frontend" / "static" / "monitor.html"
INDEX = PROJECT_ROOT / "frontend" / "static" / "index.html"
APP_CSS = PROJECT_ROOT / "frontend" / "static" / "app.css"


class StudioStageBarContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = STUDIO.read_text(encoding="utf-8")

    def test_stage_bar_grid_at_tablet_breakpoint(self):
        """≤1180px 必须是 3 列网格，不能退回纵列。"""
        self.assertIn(
            "@media (max-width: 1180px) {\n"
            "    .stage-bar { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); }",
            self.html,
        )

    def test_stage_bar_grid_at_narrow_breakpoint(self):
        """≤760px 降为 2 列，仍不是纵列。"""
        self.assertIn(
            "@media (max-width: 760px) {\n"
            "    .stage-bar { grid-template-columns: repeat(2, minmax(0, 1fr)); }",
            self.html,
        )

    def test_no_column_fallback(self):
        """旧规则 flex-direction: column 一旦回来就会把正文挤出首屏。"""
        self.assertNotIn(".stage-bar { flex-direction: column; }", self.html)

    def test_operation_bar_spans_grid(self):
        """操作条必须横跨整行，否则窄屏下会被挤到某列里。"""
        self.assertIn(".stage-act { grid-column: 1 / -1; border-left: none; }", self.html)


class MonitorHeadContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = MONITOR.read_text(encoding="utf-8")

    def test_actions_own_row_on_narrow_screen(self):
        """窄屏下按钮组必须独占一行，不能跟标题/状态挤在一起换行。"""
        self.assertIn(
            "    .mon-head .acts { flex-basis: 100%; margin-left: 0; justify-content: flex-end; }",
            self.html,
        )

    def test_danger_button_visual_weight(self):
        """删除是危险操作，不能和刷新同视觉权重（实心底 + 深边框）。"""
        self.assertIn(
            ".mon-head .acts .danger { background: var(--red-tint); border-color: var(--red-ink); color: var(--red-ink); }",
            self.html,
        )

    def test_tab_number_is_visually_separate(self):
        """tab 数字必须有独立浅底和边框，否则「指标看板1062提及」糊成一串。"""
        self.assertIn("gap: 8px;", self.html)
        self.assertIn("border: 1px solid var(--border);", self.html)


class SentimentSplitContractTest(unittest.TestCase):
    """情感三段值：每段自带标签+数字并 nowrap，折行只断在段之间。

    原来的 `正 X% · 中 Y% · 负 Z%` 是纯文本，窄卡片里折行会把圆点甩到行首。
    """

    def test_shared_component_defined(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".sentiment-split { display: flex; flex-wrap: wrap;", css)
        self.assertIn(".sentiment-split > span { white-space: nowrap;", css)

    def test_three_colored_segments_in_index(self):
        html = INDEX.read_text(encoding="utf-8")
        for cls in ("pos", "neu", "neg"):
            self.assertIn(f'<span class="{cls}">', html)
        self.assertNotIn("`正 ${fmtPct(s.pos)} · 中 ${fmtPct(s.neu)} · 负 ${fmtPct(s.neg)}`", html)

    def test_three_colored_segments_in_monitor(self):
        html = MONITOR.read_text(encoding="utf-8")
        self.assertIn("'<div class=\"sentiment-split\">' +", html)
        self.assertNotIn("' · 中 ' + fmtPct(senti.neu)", html)


class FontScaleContractTest(unittest.TestCase):
    """字号阶梯：theme.css 是唯一来源，页面不许各自写死小字号。

    此前 15 个文件散落 10/10.5/11/11.5/12px，中文在 1440 屏上低于 11px 难读。
    本次把所有 ≤10.5px 提到 caption(11px)，其余数值不变仅 token 化。
    """

    @classmethod
    def setUpClass(cls):
        cls.static_dir = PROJECT_ROOT / "frontend" / "static"
        cls.theme = (cls.static_dir / "theme.css").read_text(encoding="utf-8")

    def test_token_ladder_defined(self):
        for name, value in (
            ("--fs-caption", "11px"),
            ("--fs-label", "11.5px"),
            ("--fs-meta", "12px"),
            ("--fs-body", "13px"),
            ("--fs-title", "15px"),
            ("--fs-h1", "17px"),
        ):
            self.assertIn(f"{name}: {value}", self.theme)

    def test_no_hardcoded_tiny_font(self):
        """任何文件里都不该再有 ≤10.5px 的裸声明。"""
        violations = []
        for path in list(self.static_dir.glob("*.css")) + list(self.static_dir.glob("*.html")):
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for needle in ("font-size: 10.5px", "font-size:10.5px",
                               "font-size: 10px", "font-size:10px"):
                    if needle in line:
                        violations.append(f"{path.name}:{lineno}")
        self.assertEqual(violations, [], f"发现裸小字号：{violations}")

    def test_pages_reference_tokens(self):
        """主要页面至少引用一次字号 token，防止整页退回裸声明。"""
        for name in ("monitor.html", "studio.html", "settings.html", "app.css"):
            text = (self.static_dir / name).read_text(encoding="utf-8")
            self.assertIn("var(--fs-", text, f"{name} 没有引用字号 token")


class PublishTableContractTest(unittest.TestCase):
    """发布页渠道表：空值不给破折号，失败原因不挤在行内。

    此前 7 个渠道 × 5 列里有约 21 个「—」——真实数据就是没连过，
    但一屏破折号既没信息又难扫；失败原因塞在行尾胶囊里读不下去。
    """

    @classmethod
    def setUpClass(cls):
        cls.html = (PROJECT_ROOT / "frontend" / "static" / "publish.html").read_text(encoding="utf-8")

    def test_empty_values_have_status_hints(self):
        self.assertIn("var CH_HINT = {", self.html)
        for state in ("disconnected", "needs_config", "connected", "expired"):
            self.assertIn(f"{state}:", self.html)

    def test_no_dash_placeholder_in_channel_cells(self):
        # 渲染 channels 的三列不许再输出裸「—」；login 兜底保留（无 support 时确实未知）
        self.assertNotIn('c.last_check_note || "—"', self.html)
        self.assertNotIn('|| "—") + "</td></tr>"', self.html)

    def test_login_mode_derived_from_support(self):
        self.assertIn('c.support === "browser" ? "扫码登录" : c.support === "api" ? "API 密钥"', self.html)

    def test_failure_reason_own_row(self):
        self.assertIn('class="pub-fail"', self.html)
        self.assertNotIn("'<span class=\"tag bad\">' + esc(p.failure_reason)", self.html)

    def test_channel_table_scrolls_instead_of_crushing_cells(self):
        """窄屏下 5 列挤在半屏面板会把「未连接」拆成两行。

        给表格最小宽度触发 .table-wrap 的横向滚动，状态标签本身 nowrap。
        """
        self.assertIn("#channels table { min-width: 560px; }", self.html)
        self.assertIn("#channels td .tag { white-space: nowrap; }", self.html)


class CollectionRunsContractTest(unittest.TestCase):
    """采集任务列表：真 run 记录，无记录说人话，不编进度。"""

    @classmethod
    def setUpClass(cls):
        cls.html = MONITOR.read_text(encoding="utf-8")

    def test_runs_endpoint_is_fetched(self):
        self.assertIn('"/trackers/" + state.trackerId + "/runs?" + datesF()', self.html)

    def test_empty_state_says_no_runs(self):
        self.assertIn("本周期尚无采集任务", self.html)
        self.assertIn("采集任务列表暂时读取失败", self.html)

    def test_progress_from_real_counts(self):
        """条目进度必须用 succeeded/failed/total，不能用 run.stats 的空对象。"""
        self.assertIn('r.succeeded + r.failed) + "/" + r.total', self.html)


class BrandFilterContractTest(unittest.TestCase):
    """品牌筛选是真实维度：下拉由 tracker 列表生成，选中即切对象。"""

    @classmethod
    def setUpClass(cls):
        cls.html = MONITOR.read_text(encoding="utf-8")

    def test_brand_options_are_dynamic(self):
        """守渲染语句本身：下拉内容必须由 tracker 列表赋值，不能只查声明。"""
        self.assertNotIn('<option value="own">本品牌</option>', self.html)
        self.assertIn("bsel.innerHTML = (state.trackers || []).map(function (t)", self.html)
        self.assertIn("bsel.value = state.trackerId;", self.html)

    def test_brand_switch_reuses_single_path(self):
        """品牌下拉与左栏列表必须共用 switchTracker，避免两份逻辑漂移。"""
        self.assertIn("function switchTracker(id)", self.html)
        self.assertIn('$("brandFilter").addEventListener("change", function () {\n    switchTracker(this.value);', self.html)
        self.assertIn("if (el) switchTracker(el.dataset.tracker);", self.html)

    def test_table_browse_button_wired(self):
        self.assertIn('id="tableBrowseBtn"', self.html)
        self.assertIn('$("tableBrowseBtn").addEventListener("click"', self.html)
        self.assertIn('state.answerView = "table";', self.html)


class HomeKpiGridContractTest(unittest.TestCase):
    """首页 KPI 卡：8 张要在宽屏排 4+4，情感卡不再独占一行。"""

    @classmethod
    def setUpClass(cls):
        cls.css = APP_CSS.read_text(encoding="utf-8")

    def test_cards_use_wider_min_column(self):
        """260px 阈值让 1440 下 4 列、900 下 2 列；退回 148px 会变 7+1 断行。"""
        self.assertIn(".cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));",
                      self.css)
        self.assertNotIn("minmax(148px, 1fr)", self.css)

    def test_sentiment_no_narrow_hack(self):
        """卡片变宽后不能再把三段强行收紧成竖排兜底。"""
        self.assertNotIn(".card .sentiment-split { gap: 0; line-height: 1.35; }", self.css)


class TrendLineContractTest(unittest.TestCase):
    """折线：x 轴按真实日期、缺口用虚线，不能再退回点序号+整段消失。"""

    @classmethod
    def setUpClass(cls):
        cls.html = MONITOR.read_text(encoding="utf-8")

    def test_x_axis_uses_real_dates(self):
        self.assertIn("function dayNum(s)", self.html)
        self.assertIn("(dayNum(p.date) - t0) / span", self.html)
        self.assertNotIn("pad + i * step", self.html)

    def test_gap_uses_dashed_segment(self):
        self.assertIn('stroke-dasharray="4 4"', self.html)
        self.assertIn("gapDays > 1.5", self.html)

    def test_legend_matches_behavior(self):
        self.assertIn("虚线＝无样本区间", self.html)


class ArticleBarContractTest(unittest.TestCase):
    """文章栏：几百篇时搜索+分页，当前文章钉住，不能退回全量平铺。"""

    @classmethod
    def setUpClass(cls):
        cls.html = STUDIO.read_text(encoding="utf-8")

    def test_search_box_present(self):
        self.assertIn('id="articleSearch"', self.html)
        self.assertIn("state.articleQuery", self.html)

    def test_pagination_bounded(self):
        self.assertIn("ARTICLE_PAGE_SIZE = 10", self.html)  # 用户要10个一页选页
        self.assertIn("Math.ceil(matched.length / ARTICLE_PAGE_SIZE)", self.html)
        self.assertIn('id="articleNext"', self.html)

    def test_render_uses_paged_slice(self):
        """真正守行为：渲染的必须是分页切片，不能退回全量 matched。"""
        self.assertIn(
            "const slice = matched.slice((state.articlePage - 1) * ARTICLE_PAGE_SIZE, state.articlePage * ARTICLE_PAGE_SIZE);",
            self.html,
        )
        self.assertIn("slice.map((a) => articleChip(a, false))", self.html)

    def test_current_article_pinned(self):
        self.assertIn("pinned", self.html)
        self.assertIn("chip-current", self.html)

    def test_no_full_flatten(self):
        # 旧实现把全部文章 map 成 chip，没有分页；确认那段已被替换
        self.assertNotIn("const chips = state.articles.map((a)", self.html)


class TaskPageContractTest(unittest.TestCase):
    """优化任务页：任务不是文章，状态由数据推导，演示数据必须自报家门。

    这三条守的是设计意图本身——退回去就变成「一堆稿子平铺」：
    - 看板列名来自后端（domain/task_status.py 是唯一口径），前端不写死中文；
    - 「仅真实」是真过滤，且状态进 URL；
    - 抽屉只给发布摘要，明细归 /publish，不在两个页面各渲染一份。
    """

    @classmethod
    def setUpClass(cls):
        cls.html = (PROJECT_ROOT / "frontend" / "static" / "tasks.html").read_text(encoding="utf-8")

    def test_columns_come_from_backend(self):
        """列名与顺序读接口下发的 columns，不在前端写死中文状态表。"""
        self.assertIn("state.columns = d.columns || []", self.html)
        self.assertIn("cols.map(function (c)", self.html)
        # 前端只保留「动作措辞」映射，不保留状态中文名表
        self.assertNotIn('var STATUS_TEXT = { todo:', self.html)

    def test_real_scope_filters_and_persists(self):
        """「仅真实」是真过滤：参数传给接口，且状态进 URL（刷新保住）。"""
        self.assertIn('G.get("/trackers/" + t + "/tasks" + qs)', self.html)
        self.assertIn('"&q=" + encodeURIComponent(state.q)', self.html)
        self.assertIn('searchParams.set("data", "real")', self.html)
        self.assertIn('new URLSearchParams(location.search)', self.html)
        self.assertIn('params.get("data")', self.html, "数据范围要从 URL 恢复")

    def test_provenance_badge_uses_shared_classes(self):
        """来源徽标类名由 data_provenance.STYLES 规定，页面不许自己起名。"""
        for cls in ("source-real", "source-demo", "source-unknown"):
            self.assertIn(cls, self.html, f"缺来源徽标样式 {cls}")
        css = (PROJECT_ROOT / "frontend" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".tag.source-real", css, "来源徽标样式没提到公共样式表")

    def test_advance_buttons_come_from_backend(self):
        """推进按钮读 allowed_transitions，前端不自己判断哪些迁移合法。"""
        self.assertIn("t.allowed_transitions", self.html)
        self.assertIn('"/tasks/" + encodeURIComponent(t.id) + "/advance"', self.html)

    def test_publish_details_not_duplicated(self):
        """发布明细归 /publish：这里只给摘要 + 链接，不重复渲染整张表。"""
        self.assertIn("/publish?tracker=", self.html)
        self.assertNotIn('id="pubs"', self.html, "发布记录整表又搬回来了")

    def test_close_requires_verdict_in_ui(self):
        """结案必须先选结论，不能替用户猜「有效」。"""
        self.assertIn('target === "closed"', self.html)
        self.assertIn("verdict", self.html)


class OpportunityToTaskContractTest(unittest.TestCase):
    """机会页 → 任务：机会能落成任务实体，并带上当时的分数快照。

    机会分的口径会变（OPPORTUNITY_WEIGHTS 已改过一次），存快照才能回答
    「当时为什么决定做这一篇」。
    """

    def test_opportunity_page_can_create_task(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "opportunities.html").read_text(encoding="utf-8")
        self.assertIn("data-gen-task", html)
        self.assertIn('source: "opportunity"', html)
        self.assertIn("source_snapshot", html)

    def test_opportunity_hides_button_when_task_exists(self):
        """已派过任务的问题不再给「生成任务」，避免反复点。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "opportunities.html").read_text(encoding="utf-8")
        self.assertIn("tasks/by-question", html)
        self.assertIn("已派任务", html)

    def test_studio_links_back_to_task(self):
        """工作室建稿后回写任务，让任务从待写自动推进到写作中。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn('get("task")', html)
        self.assertIn('"/tasks/" + encodeURIComponent(TASK_ID) + "/article"', html)
        self.assertIn("linkTask(created.id)", html)


class CsrfInjectionContractTest(unittest.TestCase):
    """不加载 app.js 的页面若发写请求，必须自己注入 CSRF 头。

    真 bug：settings.html / reports.html 自写 api() 只发 Content-Type，
    鉴权开启时所有写操作 403。HTTP 层测试（TestClient 手动带头）全绿，
    只有真浏览器点一遍才发现。这里把"哪些页面必须自带 CSRF 注入"写成静态契约，
    以后新增页面漏了能在单测阶段抓到，不必等浏览器 E2E。
    """

    # 有写操作（POST/PATCH/DELETE/PUT）但不加载 app.js 的页面。
    # studio.html 已有注入；login.html 的登录 POST 走服务端豁免，不算。
    WRITE_PAGES_WITHOUT_APP_JS = ("settings.html", "reports.html", "studio.html")

    def test_every_write_page_injects_csrf_header(self):
        static = PROJECT_ROOT / "frontend" / "static"
        for name in self.WRITE_PAGES_WITHOUT_APP_JS:
            html = (static / name).read_text(encoding="utf-8")
            self.assertIn("csrfToken()", html, f"{name} 缺 csrfToken 读取")
            self.assertIn('"X-CSRF-Token"', html, f"{name} 的 api() 没注入 CSRF 头")

    def test_csrf_header_merged_not_replacing_content_type(self):
        """注入头时不能让 options.headers 覆盖掉 Content-Type（否则 JSON body 解析失败）。"""
        static = PROJECT_ROOT / "frontend" / "static"
        for name in ("settings.html", "reports.html"):
            html = (static / name).read_text(encoding="utf-8")
            self.assertIn(
                'Object.assign({ "Content-Type": "application/json" }, options.headers || {})',
                html,
                f"{name} 的 headers 合并写错了，会丢 Content-Type",
            )


class OpportunityToStudioLoopContractTest(unittest.TestCase):
    """「发现机会 → 写这篇」闭环：真实试点对象必须能落成草稿。

    之前 studio.html 把 TRACKER 写死成演示对象，机会页跳过来时问题归属
    被后端拒（QuestionNotFoundError），真实数据所在对象 0 篇文章。
    """

    def test_studio_tracker_comes_from_url(self):
        html = STUDIO.read_text(encoding="utf-8")
        self.assertIn('new URLSearchParams(location.search).get("tracker")', html)
        self.assertNotIn(
            'const TRACKER = "11111111-1111-1111-1111-111111111111";',
            html,
            "TRACKER 又写死成演示对象了",
        )

    def test_opportunity_link_carries_tracker(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "opportunities.html").read_text(encoding="utf-8")
        self.assertIn("/studio?tracker=", html)
        self.assertIn("encodeURIComponent(G.tracker())", html)

    def test_fill_trackers_honors_url_tracker(self):
        js = (PROJECT_ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('new URLSearchParams(location.search).get("tracker")', js)
        self.assertIn("sel.value = wanted", js)


class PublishLinkHonestyContractTest(unittest.TestCase):
    """发布页回链：种子 demo 假链不能渲染成可点真实回链。

    隔壁在 tasks.html 做了 isValidUrl 排除 demo-article，publish.html 曾漏掉——
    4 条 published 全是假 URL 却显示可点「回链 →」，像是真发布成功过。
    """

    def test_publish_page_excludes_demo_fake_links(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "publish.html").read_text(encoding="utf-8")
        self.assertIn("function isValidUrl", html)
        self.assertIn("/demo-article/i", html)
        self.assertIn("演示回链", html)
        self.assertIn("isValidUrl(p.published_url)", html)


class AnswerChatViewContractTest(unittest.TestCase):
    """回答详情呈现为对话气泡（头像+名字+左右气泡），不是纯文字墙。

    老板反馈：回答页纯文字不合格，要像参考系统那样带模型头像和名字。
    守模型显示名口径与后端 domain/channels.py 一致。
    """

    def test_answer_page_renders_chat_bubbles(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "answer.html").read_text(encoding="utf-8")
        self.assertIn("chat-head", html)
        self.assertIn("bubble-row mine", html, "用户提问气泡要在右侧")
        self.assertIn("bubble ai", html)
        self.assertIn("UIModelLogos", html, "answer.html 必须从单一数据源取官方 logo")
        # 显示名集中在 model-logos.js，渲染时用 m.label 动态取
        logos = (PROJECT_ROOT / "frontend" / "static" / "model-logos.js").read_text(encoding="utf-8")
        for label in ("DeepSeek", "Kimi", "豆包", "文心一言"):
            self.assertIn(label, logos, f"模型显示名缺失: {label}")

    def test_model_labels_match_backend_channels(self):
        from geo.domain.channels import CHANNELS
        labels = {c["label"] for c in CHANNELS}
        logos = (PROJECT_ROOT / "frontend" / "static" / "model-logos.js").read_text(encoding="utf-8")
        # 显示名集中在 model-logos.js（单一数据源），至少覆盖后端 8 模型
        for label in ("豆包", "DeepSeek", "Kimi", "千问", "元宝", "文心一言", "夸克 AI", "Bing AI"):
            self.assertIn(label, logos, f"模型 {label} 前端缺失")


class ModelBadgeContractTest(unittest.TestCase):
    """全局模型名徽章：所有表格/列表用「头像+名字」，不再纯文字 model_key。

    参考系统 AI平台列带 Kimi 头像+名字，我们此前全是纯文字。抽到 app.js
    公共函数 + app.css 样式，各页面统一调用，避免重复代码与口径漂移。
    """

    def test_app_exports_model_badge(self):
        js = (PROJECT_ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        css = (PROJECT_ROOT / "frontend" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn("modelBadge: modelBadge", js, "app.js 未导出 modelBadge")
        self.assertIn(".model-badge-av", css, "app.css 缺头像样式")
        logos = (PROJECT_ROOT / "frontend" / "static" / "model-logos.js").read_text(encoding="utf-8")
        for label in ("豆包", "DeepSeek", "Kimi", "千问", "元宝", "文心一言", "夸克 AI", "Bing AI"):
            self.assertIn(label, logos, f"模型显示名缺失: {label}")

    def test_pages_use_model_badge(self):
        static = PROJECT_ROOT / "frontend" / "static"
        # 这些页面有模型名表格/列表，必须走公共徽章函数
        for name in ("index.html", "monitor.html", "insight.html",
                     "opportunities.html", "pilot.html", "publish.html"):
            html = (static / name).read_text(encoding="utf-8")
            self.assertIn("modelBadge(", html, f"{name} 未使用模型徽章")


class ApiPathPrefixContractTest(unittest.TestCase):
    """G.get/post 内部 API 已含 /v1，页面调用不得再传 /v1 前缀。

    update.html 曾 5 处写成 G.get("/v1/system/update/...")，拼成 /v1/v1/...
    全 404——系统更新页整个坏掉。这里守住全站不再出现重复前缀。
    """

    def test_no_double_v1_prefix(self):
        import re
        static_dir = PROJECT_ROOT / "frontend" / "static"
        violations = []
        for path in static_dir.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            for m in re.finditer(r"G\.(get|post|patch|del)\(\s*[\"'`]/v1/", text):
                line = text[: m.start()].count("\n") + 1
                violations.append(f"{path.name}:{line}")
        self.assertEqual(violations, [], f"这些页面把 /v1 传给了已含 /v1 的 G 方法：{violations}")

    def test_update_page_calls_correct_paths(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "update.html").read_text(encoding="utf-8")
        self.assertIn('G.get("/system/update/status")', html)
        self.assertNotIn('"/v1/system/update/', html)
        self.assertEqual(html.count("/system/update/"), 5, "更新页 5 个接口路径应都不带 /v1")


class AiGenerateButtonContractTest(unittest.TestCase):
    """工作室 AI 生成草稿按钮：接后端 generate 接口，失败显式报错不假造。

    后端 ffedaa5 落地了 POST /trackers/{id}/articles/generate，前端按钮曾没接。
    """

    def test_ai_generate_button_wired(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn('id="aiGenerate"', html, "AI 生成按钮缺失")
        self.assertIn('id="aiHint"', html, "生成状态提示缺失")
        self.assertIn('"/articles/generate"', html, "未接后端 generate 接口")
        self.assertIn("生成中", html, "缺 loading 提示")

    def test_failure_is_honest(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn("AI 生成失败：", html, "失败没有显式报错")
        self.assertIn("e.status === 503", html, "无 key 503 没有专门提示")
        # 不允许静默吞掉错误假装成功
        self.assertNotIn('catch (e) {}', html)


class E2EScriptAuthContractTest(unittest.TestCase):
    """AI 生成按钮 E2E 必须能在默认鉴权环境跑，不能只在免鉴权环境绿。

    默认服务开鉴权，直接 navigate /studio 会被 302 到登录页；脚本若无登录检测，
    报晦涩 CDP 异常（隔壁踩过）。Node fetch 不带 cookie 也会 401。
    """

    def test_aigen_script_handles_auth(self):
        script = (PROJECT_ROOT / "backend" / "scripts" / "aigenbuttoncheck.mjs").read_text(encoding="utf-8")
        self.assertIn('location.pathname', script, "缺当前页检测")
        self.assertIn('"/login"', script, "缺登录页检测")
        self.assertIn("admin123", script, "缺自动登录凭据")
        # count 必须在浏览器里 fetch（带 cookie），不能用 Node fetch
        self.assertIn("await ev(`(async function(){", script, "文章数读取未走浏览器 cookie")


class AssistantDrawerHonestyContractTest(unittest.TestCase):
    """助手抽屉：DeepSeek key 已配，对话必须真接，空壳文案不许回来。

    2026-11-27 修正：此前顶栏抽屉写「助手对话需 key 未接入」，与
    /v1/assistant/ask 真调 DeepSeek 的事实矛盾，用户据此判断「key 白给了」。
    现在首页与全站顶栏共用 assistant-ui.js 一份实现。
    """

    def test_global_drawer_mounts_real_assistant(self):
        js = (PROJECT_ROOT / "frontend" / "static" / "global-bar.js").read_text(encoding="utf-8")
        self.assertIn("GEOAssistantUI.create", js, "顶栏没挂真助手")
        self.assertIn("globalAiButton", js, "顶栏助手入口丢了")
        self.assertNotIn("需 key，未接入", js, "空壳文案回退了")
        self.assertNotIn("查看接入状态（当前未接入）", js, "按钮还在自称未接入")

    def test_shared_assistant_keeps_contract(self):
        ui = (PROJECT_ROOT / "frontend" / "static" / "assistant-ui.js").read_text(encoding="utf-8")
        self.assertIn("/assistant/ask", ui, "没调真助手接口")
        self.assertIn("X-CSRF-Token", ui, "写请求缺 CSRF")
        self.assertIn("真实数据快照", ui)
        self.assertIn("DeepSeek", ui)
        # 只查用户可见的文案构造，不查注释里「不显示余额」这类说明文字。
        self.assertNotIn("发送（扣 3 分）", ui, "发送按钮还带扣分文案")
        self.assertNotIn('"扣 " + data.cost', ui, "气泡 meta 还在拼扣分")
        self.assertNotIn("data.balance", ui, "气泡 meta 还在读余额")
        self.assertIn("UIModelLogos.LOGO.deepseek", ui, "头像没走官方 logo 单一数据源")

    def test_no_credit_ui_anywhere(self):
        """自用系统不搞计费：全局徽章、积分流水、余额监听都不许回来。

        查功能符号（DOM id / 接口 / 事件名 / 用户可见文案），不查注释里的说明。
        """
        js = (PROJECT_ROOT / "frontend" / "static" / "global-bar.js").read_text(encoding="utf-8")
        studio = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        for label, src in (("global-bar.js", js), ("studio.html", studio)):
            for symbol in ("creditBadge", "creditDialog", "globalCreditBalance",
                           "/credits", "loadCredits", "fmtCredit"):
                self.assertNotIn(symbol, src, f"{label} 计费符号 {symbol} 回退了")
        self.assertNotIn("geo:credits-changed", js, "余额刷新监听该一并删除")
        self.assertNotIn(">积分 <", studio, "工作室徽章文案回退了")

    def test_nav_injects_shared_scripts_before_global_bar(self):
        nav = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "nav.py").read_text(encoding="utf-8")
        self.assertLess(
            nav.index('/static/assistant-ui.js'),
            nav.index('/static/global-bar.js'),
            "共享脚本必须在顶栏脚本前加载",
        )
        self.assertIn('/static/model-logos.js', nav)
        self.assertIn('/static/markdown.js', nav)


class E2EAuthAdaptationContractTest(unittest.TestCase):
    """所有 CDP E2E 脚本必须适配默认鉴权环境（同类问题出现过 3 次）。

    规则已升级到 .workbuddy/memory/MEMORY.md。这里守脚本不退化。
    """

    def test_all_e2e_scripts_handle_auth(self):
        scripts_dir = PROJECT_ROOT / "backend" / "scripts"
        for name in (
            "aigenbuttoncheck.mjs", "aifactcheck.mjs", "p5check.mjs",
            "authflowcheck.mjs", "interactioncheck.mjs", "taskcheck.mjs",
        ):
            src = (scripts_dir / name).read_text(encoding="utf-8")
            self.assertIn('"/login"', src, f"{name} 缺登录页检测")
            self.assertIn("admin123", src, f"{name} 缺自动登录凭据")
            # 不能有 Node 侧直接 fetch BASE+/v1（不带 cookie 会 401）
            self.assertNotIn("fetch(BASE + \"/v1/", src, f"{name} 用了 Node fetch 读接口")

    def test_interactioncheck_reads_api_inside_browser(self):
        """该脚本原来在默认鉴权下直接退出；修后必须真登录并在浏览器内读接口。"""
        src = (PROJECT_ROOT / "backend" / "scripts" / "interactioncheck.mjs").read_text(encoding="utf-8")
        self.assertIn("async function api(path", src, "缺浏览器内 fetch 封装")
        self.assertIn("X-CSRF-Token", src, "写请求没带 CSRF")
        self.assertNotIn('GEO_AUTH_REQUIRED=0 python', src, "还在让人切免鉴权环境")

    def test_node_fetch_scripts_handle_auth(self):
        """pagecheck 是纯 Node fetch 脚本（非浏览器），登录方式不同：POST /login 拿 cookie。"""
        src = (PROJECT_ROOT / "backend" / "scripts" / "pagecheck.mjs").read_text(encoding="utf-8")
        self.assertIn('method: "POST"', src, "缺 POST 登录")
        self.assertIn("geo_session=", src, "缺 session cookie 提取")
        self.assertIn("Cookie: sessionCookie", src, "请求没带 cookie")
        self.assertIn("admin123", src, "缺登录凭据")
        self.assertNotIn("fetch(BASE + path)", src, "页面 HTML 请求没带 cookie")

    def test_no_bare_node_v1_fetch_without_auth(self):
        """扫全部 E2E 脚本：有裸 Node fetch /v1 的，必须带 cookie 或明确降级提示。

        同类问题已出现 4 次。这里改成全站守门，而不是等第 5 次再补一个脚本名。
        browsercheck 有 401 提示属优雅降级，放行；其余必须已适配鉴权。
        """
        import re
        scripts_dir = PROJECT_ROOT / "backend" / "scripts"
        violations = []
        for path in scripts_dir.glob("*.mjs"):
            src = path.read_text(encoding="utf-8")
            # 裸 Node fetch `${BASE}/v1/...`（浏览器内 fetch('/v1/...') 不算）
            bare = re.findall(r"fetch\(\s*`?\$\{BASE\}/v1/[^`'\s]*", src)
            if not bare:
                continue
            has_auth = (
                "geo_session" in src                       # Node 侧登录拿 cookie
                or "admin123" in src                  # 浏览器侧登录
                or ("用 GEO_AUTH_REQUIRED=0" in src)        # 明确的降级提示
            )
            if not has_auth:
                violations.append(f"{path.name} ({len(bare)} 处裸 fetch)")
        self.assertEqual(violations, [], f"这些脚本在默认鉴权环境会静默失败：{violations}")


class ServiceLedgerContractTest(unittest.TestCase):
    """服务台账与资料归档（SOP 第一步）：轻量内部版，存 tracker.settings。

    决策 012：不加客户表、不做多租户/角色。字段对应 SOP 表一/表二/表三。
    """

    def test_settings_panel_has_sop_fields(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "settings.html").read_text(encoding="utf-8")
        self.assertIn("saveLedger", html, "台账保存按钮缺失")
        for field in ("ldgPackage", "ldgPrice", "ldgStart", "ldgOwner", "ldgPhone",
                      "t1Intro", "t1Cases", "t1Honors", "t1Expertise",
                      "t2Accounts", "t3Words"):
            self.assertIn(f'id="{field}"', html, f"SOP 字段缺失: {field}")
        self.assertIn("service:", html, "未写 service 子对象")
        self.assertIn("assets:", html, "未写 assets 子对象")

    def test_backend_merges_settings_without_dropping_website(self):
        repo = (PROJECT_ROOT / "backend" / "src" / "geo" / "repositories" / "config_repository.py").read_text(encoding="utf-8")
        self.assertIn("def merge_tracker_settings", repo)
        self.assertIn("deep_merge", repo, "必须深合并，否则分次保存表一/表三会互相覆盖")

    def test_ledger_photo_field_points_to_real_assets(self):
        """台账照片字段不能手填路径假装登记，要显示真实归档进度+引导到 /files。

        隔壁做了资料归档页(files.html)真上传，台账曾留个手填框造成两处脱节。
        """
        html = (PROJECT_ROOT / "frontend" / "static" / "settings.html").read_text(encoding="utf-8")
        self.assertIn('id="t1AssetStatus"', html, "缺真实归档状态展示位")
        self.assertIn("loadAssetStatus", html, "没拉真实归档数据")
        self.assertIn("/trackers/${id}/assets", html, "没读 assets 接口")
        self.assertIn('href="/files"', html, "缺去资料归档页的引导链接")
        self.assertNotIn("这里记路径", html, "旧的手填路径误导文案还在")

    def test_fact_source_badges_distinguish_firstparty(self):
        """事实来源要区分第一方自述与外部信源——审核判断需要，别都用灰色小字。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn("function sourceTagHtml", html, "缺来源分类函数")
        self.assertIn("source-tag firstparty", html, "缺第一方自述徽章")
        self.assertIn("source-tag external", html, "缺外部信源徽章")
        self.assertIn("客户档案|人工参考", html, "第一方自述识别不完整")
        self.assertIn("rel=\"noopener noreferrer\"", html, "外链缺安全 rel")
        self.assertIn("需人工核实", html, "缺口径说明")

    def test_keyboard_focus_ring_visible(self):
        """WCAG 2.4.11：键盘焦点环要实色可见，且不能被 input:focus 的 outline:none 盖掉。"""
        css = (PROJECT_ROOT / "frontend" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn("focus-visible", css, "缺键盘焦点样式")
        self.assertIn("outline: 2px solid var(--accent)", css, "焦点环不是实色 accent")
        self.assertNotIn("outline: 2px solid rgba(108, 92, 231, .45)", css, "旧的低透明焦点环还在")
        # 顺序铁律：focus-visible 规则必须在 input:focus(outline:none) 之后，
        # 同为 (0,1,1) 优先级，否则 outline:none 会盖掉键盘焦点环。
        fv_pos = css.find("button:focus-visible")
        input_focus_pos = css.find("input:focus, select:focus")
        self.assertGreater(fv_pos, input_focus_pos, "focus-visible 必须定义在 :focus 之后，否则焦点环被盖")

    def test_intervention_followup_panel(self):
        """SOP 第三步缺口：采集健康告警后要有人工干预跟进记录（存 settings.interventions）。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "monitor.html").read_text(encoding="utf-8")
        self.assertIn("interventionHtml", html, "缺干预面板渲染")
        self.assertIn("settings: { interventions", html, "干预记录没写进 settings")
        for t in ("官媒投喂", "三方高权媒体投喂"):
            self.assertIn(t, html, f"缺干预类型: {t}")
        self.assertIn("data-int-del", html, "缺删除干预记录入口")
        # 提示状态不能被重渲染冲掉（踩过这个坑）
        self.assertIn("preserveInterventionState", html, "缺保留提示标志，保存后用户看不到反馈")

    def test_table2_table3_boundary_notes(self):
        """SOP 缺口1/2 拍板结果：表二账号与发布渠道、表三词与问题集保持分离，
        界面必须讲清楚边界，别让用户误以为填了就能发文/就会被采集。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "settings.html").read_text(encoding="utf-8")
        self.assertIn("填了不会自动获得发文能力", html, "表二没讲清与发布渠道的边界")
        self.assertIn('href="/studio"', html, "表二缺去内容工作室连渠道的引导")
        self.assertIn("不会自动变成被采集的问题", html, "表三没讲清与问题集的边界")

    def test_table3_words_fill_import_box(self):
        """表三 GEO 词一键填入导入框：只填文本、去重、不自动导入、不替用户加核心标记。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "settings.html").read_text(encoding="utf-8")
        self.assertIn('id="t3FillImport"', html, "缺填入导入框按钮")
        self.assertIn("new Set", html, "缺去重，重复的 GEO 词会被填多次")
        self.assertIn("不自动导入", html, "没讲清只填文本不导入的边界")
        # 填入逻辑必须写 importText，不能另建一套隐藏的问题写入
        self.assertIn('$("importText").value', html, "没填进现有导入框")

    def test_ai_assistant_entry_contract(self):
        """E4 助手：工作台有入口，交互与诚实文案在共享 UI；自用系统不搞计费。"""
        html = (PROJECT_ROOT / "frontend" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="assistantBtn"', html, "工作台缺助手入口")
        self.assertIn("GEOAssistantUI.create", html, "首页没接共享助手实现")
        ui = (PROJECT_ROOT / "frontend" / "static" / "assistant-ui.js").read_text(encoding="utf-8")
        self.assertIn('"/assistant/ask"', ui, "助手没调真实接口")
        self.assertIn("真实数据快照", ui, "没明示数据来自真实快照")
        self.assertIn("DeepSeek", ui, "没明示真调 LLM")
        self.assertNotIn("扣 3 分", ui, "自用系统不该有扣分文案")
        # 助手气泡用 DeepSeek 官方 logo（从单一数据源取，不内联 path）
        self.assertIn("UIModelLogos.LOGO.deepseek", ui, "助手气泡没用官方 logo 单一数据源")
        self.assertIn("asst-av", ui, "助手头像容器缺失")
        self.assertIn("AI 助手 · DeepSeek", ui, "助手身份没标明 DeepSeek")
        self.assertNotIn("M23.748", ui, "助手不该内联 logo path，应从 model-logos.js 取")
        chat = (PROJECT_ROOT / "backend" / "src" / "geo" / "services" / "assistant_chat_service.py").read_text(encoding="utf-8")
        self.assertIn("def ask_for_tracker", chat, "问答编排没留在 chat service")
        self.assertNotIn("credit", chat.lower(), "chat service 不该再碰计费")
        billing_file = PROJECT_ROOT / "backend" / "src" / "geo" / "services" / "assistant_billing_service.py"
        self.assertFalse(billing_file.exists(), "计费 service 没删干净")

    def test_demo_reset_is_safe_and_reversible(self):
        """演示资料回滚：只清演示对象、深合并传 null 覆盖、只删 demo_ 资产、保留其它键。"""
        p = PROJECT_ROOT / "backend" / "scripts" / "reset_demo_profile.mjs"
        self.assertTrue(p.exists(), "缺回滚脚本——seed 可复现但不可回滚，承诺没兑现")
        src = p.read_text(encoding="utf-8")
        self.assertIn("11111111-1111-1111-1111-111111111111", src, "回滚必须锁定演示对象")
        self.assertNotIn("78212285", src, "回滚脚本绝不能出现真实试点对象")
        # 深合并传 {} 会保留原值，只有 null 能清空——这是回滚能否生效的关键
        self.assertIn("service:null,assets:null", src, "必须用 null 覆盖，传 {} 清不掉")
        self.assertIn("demo_", src, "资产清理必须限定 demo_ 前缀，不能误删其它资产")
        self.assertIn("otherKeys", src, "必须验证 settings 其它键未被误删")
        # 落地页读 null 靠 isinstance(dict) 守护，不能让回滚后页面崩
        site = (PROJECT_ROOT / "backend" / "src" / "geo" / "services" / "site_service.py").read_text(encoding="utf-8")
        self.assertIn('isinstance(settings.get("service"), dict)', site, "落地页必须守护 null，否则回滚后 500")


class ModelLogoContractTest(unittest.TestCase):
    """8 家 AI 头像用官方 logo：单一数据源、所有页面接入、豆包不再是「豆」字。"""

    MODELS = ("deepseek", "doubao", "kimi", "qwen", "yuanbao", "wenxin", "quark", "bing")

    @classmethod
    def setUpClass(cls):
        static = PROJECT_ROOT / "frontend" / "static"
        cls.logos = (static / "model-logos.js").read_text(encoding="utf-8")
        cls.appjs = (static / "app.js").read_text(encoding="utf-8")
        cls.answer = (static / "answer.html").read_text(encoding="utf-8")
        cls.pages = list(static.glob("*.html"))

    def test_all_official_logos_present_as_graphics(self):
        for m in self.MODELS:
            self.assertIn("%s: {" % m, self.logos, "%s 不在官方 logo 数据源里" % m)
        # 8 个 logo 值必须是 SVG/PNG 图形，不是汉字/字母
        import re
        values = re.findall(r'^\s{4}\w+: ("(?:<svg|data:image|.{0,3})[^\n]*)",?$', self.logos, re.M)
        graphic = [v for v in values if v.startswith('"<svg') or "data:image" in v]
        self.assertGreaterEqual(len(graphic), 8, "官方 logo 图形不足 8 个，可能有模型退回文字")
        self.assertNotIn('"豆"', self.logos, "豆包不能用「豆」字冒充官方 logo")

    def test_official_brand_colors_kept(self):
        for token, name in [("#1e37fc", "豆包蓝"), ("#37e1be", "豆包绿"), ("#a569ff", "豆包紫"),
                            ("#38cf6f", "元宝绿"), ("#167adf", "文心蓝"), ("#4D6BFE", "DeepSeek 蓝")]:
            self.assertIn(token, self.logos, "丢了官方配色 %s" % name)
        self.assertIn("data:image/png;base64", self.logos, "夸克缺官网 favicon 蓝环")

    def test_single_source_used_by_app_and_answer(self):
        self.assertIn("window.UIModelLogos", self.appjs, "app.js 必须从单一数据源取 logo")
        self.assertIn("window.UIModelLogos", self.answer, "answer.html 必须从单一数据源取 logo（不许两张皮）")
        self.assertNotIn("DEEPSEEK_WHALE", self.appjs, "app.js 还有内联 logo 副本")
        self.assertNotIn("DEEPSEEK_WHALE", self.answer, "answer.html 还有内联 logo 副本")
        self.assertNotIn('abbr: "豆"', self.appjs + self.answer, "还有「豆」字头像残留")
        # app.js 的 IIFE 无 root 参数，必须用 window（曾踩过 root 未定义导致整个 IIFE 挂掉）
        self.assertIn("var U = window.UIModelLogos;", self.appjs, "必须用 window，否则 root 未定义 GEO 全挂")
        self.assertNotIn("var U = root.UIModelLogos", self.appjs, "root 未定义会让 window.GEO 失效")

    def test_every_page_using_app_js_loads_logos_first(self):
        for page in self.pages:
            src = page.read_text(encoding="utf-8")
            if 'src="/static/app.js"' not in src:
                continue
            logo_pos = src.find('src="/static/model-logos.js"')
            app_pos = src.find('src="/static/app.js"')
            self.assertGreaterEqual(logo_pos, 0, "%s 没引入 model-logos.js，徽章会退回文字" % page.name)
            self.assertLess(logo_pos, app_pos, "%s 必须在 app.js 之前加载 model-logos.js" % page.name)


class MultiChannelAccountContractTest(unittest.TestCase):
    """同平台多发布账号：接口+界面+诚实边界（共用登录态，不假装独立）。"""

    def test_backend_create_delete_guards(self):
        repo = (PROJECT_ROOT / "backend" / "src" / "geo" / "repositories" / "sqlite_repository.py").read_text(encoding="utf-8")
        self.assertIn("def create_channel(", repo, "缺创建账号仓库函数")
        self.assertIn("def delete_channel(", repo, "缺删除账号仓库函数")
        self.assertIn("channel_has_publications", repo, "删除必须查发布记录，保住归因链")
        app = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")
        self.assertIn("async def create_channel(", app, "缺创建账号接口")
        self.assertIn("async def delete_channel(", app, "缺删除账号接口")
        self.assertIn('Route(f"{settings.api_prefix}/channels", create_channel, methods=["POST"])',
                      app, "创建接口没注册")

    def test_frontend_add_ui_and_honest_boundary(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn('id="addAccountBtn"', html, "缺添加账号按钮")
        self.assertIn("addChannelAccount", html, "添加账号没绑事件")
        self.assertIn("data-del=", html, "缺删除账号入口")
        # 诚实边界：必须写明同平台共用登录态，不能让用户以为每个账号独立登录
        self.assertIn("同一平台账号共用本机浏览器登录态", html, "没讲清共用登录态的边界")


class CrossPageLinkageContractTest(unittest.TestCase):
    """跨页联动：跳内容工作室带 tracker 上下文（app.js 全局 + answer 页单独处理）。"""

    def test_app_js_links_studio_with_tracker(self):
        js = (PROJECT_ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('a[href="/studio"]', js, "app.js 没拦截跳工作室的链接")
        self.assertIn('"/studio?tracker=" + encodeURIComponent(tid)', js, "没把当前对象拼进 URL")
        self.assertIn('var sel = $("tracker")', js, "没读当前页面的 tracker 下拉")

    def test_answer_page_links_studio_with_tracker(self):
        # answer.html 不引入 app.js，必须自己处理侧栏链接
        html = (PROJECT_ROOT / "frontend" / "static" / "answer.html").read_text(encoding="utf-8")
        self.assertIn('a[href="/studio"]', html, "答案详情没处理跳工作室链接")
        self.assertIn("d.tracker_id", html, "没用答案所属对象做联动")
        self.assertIn('"/studio?tracker=" + encodeURIComponent(d.tracker_id)', html, "侧栏链接没带对象")


class ArticleFilterContractTest(unittest.TestCase):
    """文章栏增强：状态筛选 + 排序，与搜索/分页/钉住共存。"""

    def test_status_filter_and_sort_present(self):
        html = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn('articleStatus: ""', html, "state 缺状态筛选字段")
        self.assertIn('articleSort: "new"', html, "state 缺排序字段")
        self.assertIn('class="afilter', html, "缺状态筛选按钮")
        self.assertIn('id="articleSort"', html, "缺排序下拉")
        # 筛选逻辑必须真的按 status 过滤，不能只画 UI
        self.assertIn("state.articleStatus && a.status !== state.articleStatus", html, "筛选没生效")
        self.assertIn('state.articleSort === "title"', html, "排序没生效")


class DirectDeleteContractTest(unittest.TestCase):
    """自用系统不搞二次确认：所有删除点一次即生效，成功/失败仍要有反馈。

    2026-11-27 用户反馈「每次都要确认太麻烦」。此前删除确认分散在
    window.confirm / 自定义 dialog / 手打对象名三种形态，这里统一守住不再回退。
    """

    def test_no_delete_confirmation_in_any_page(self):
        pages = ("files.html", "studio.html", "settings.html", "monitor.html")
        for name in pages:
            src = (PROJECT_ROOT / "frontend" / "static" / name).read_text(encoding="utf-8")
            self.assertNotIn("window.confirm", src, f"{name} 的 confirm 回来了")
            for symbol in ("delDialog", "delOk", "delInput", "confirmDialog", "confirmDelete"):
                self.assertNotIn(symbol, src, f"{name} 的确认弹窗 {symbol} 回来了")

    def test_delete_still_gives_feedback(self):
        """去掉确认不等于静默——删除结果仍要让用户看见。"""
        files = (PROJECT_ROOT / "frontend" / "static" / "files.html").read_text(encoding="utf-8")
        studio = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        settings = (PROJECT_ROOT / "frontend" / "static" / "settings.html").read_text(encoding="utf-8")
        monitor = (PROJECT_ROOT / "frontend" / "static" / "monitor.html").read_text(encoding="utf-8")
        self.assertIn('"已删除"', files, "资料删除没有状态反馈")
        self.assertIn('toast("账号已删除"', studio, "账号删除没有 toast")
        self.assertIn("已删除别名", settings, "别名删除没有 toast")
        self.assertIn("已删除「", monitor, "监控对象删除没有 toast")

    def test_update_confirmation_intentionally_kept(self):
        """更新会重启服务，不是删除——这道确认按范围保留。"""
        update = (PROJECT_ROOT / "frontend" / "static" / "update.html").read_text(encoding="utf-8")
        self.assertIn("window.confirm", update, "更新确认被误删了")


class AddQuestionEntryTest(unittest.TestCase):
    """问题监控页必须能就地把问题加到现有集（用户 2026-12-01 明确要求）。"""

    @classmethod
    def setUpClass(cls):
        cls.monitor = (PROJECT_ROOT / "frontend" / "static" / "monitor.html").read_text(encoding="utf-8")

    def test_button_and_dialog_exist(self):
        self.assertIn('id="addQuestionBtn"', self.monitor, "监控页缺「＋ 添加问题」按钮")
        self.assertIn('id="addQuestionDrawer"', self.monitor, "缺追加问题的弹窗")

    def test_wires_to_append_not_new_set(self):
        # 必须走 POST /questions（追加到当前生效集），不能调 question-sets 新建集。
        self.assertIn(
            'G.post("/trackers/" + state.trackerId + "/questions"',
            self.monitor,
            "添加问题没接到追加接口",
        )
        self.assertNotIn(
            'G.post("/trackers/" + state.trackerId + "/question-sets"',
            self.monitor,
            "不该新建问题集——用户要的是在原有基础上加",
        )

    def test_shows_current_count_before_append(self):
        # 弹窗要明确告诉用户加到哪个集：显示当前问题数是可验证事实，不编造集名。
        self.assertIn("aqScope", self.monitor)
        self.assertIn("已有 ", self.monitor)
        self.assertIn("新问题会追加到同一个问题集", self.monitor)

    def test_feedback_covers_duplicates(self):
        self.assertIn("跳过重复", self.monitor, "去重结果要回显，否则用户以为没加上")


class AuditRound2TextContract(unittest.TestCase):
    """2026-12-01 第二轮审查的文案/时序修复，防回退。"""

    @classmethod
    def setUpClass(cls):
        root = PROJECT_ROOT / "frontend" / "static"
        cls.monitor = (root / "monitor.html").read_text(encoding="utf-8")
        cls.settings = (root / "settings.html").read_text(encoding="utf-8")
        cls.login = (root / "login.html").read_text(encoding="utf-8")
        cls.update = (root / "update.html").read_text(encoding="utf-8")
        cls.readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    def test_no_hardcoded_long_tail_once(self):
        for name, src in (("monitor", self.monitor), ("settings", self.settings)):
            self.assertNotIn("长尾 1 次", src, f"{name} 仍写死长尾 1 次（实际已改 3）")
            self.assertNotIn("长尾（每日 1 次）", src, f"{name} 的下拉仍写死次数")
        self.assertIn("按采样计划", self.monitor, "采样次数应指向真实计划，不写死")

    def test_competitor_empty_state_not_claiming_missing_feature(self):
        self.assertNotIn("自动识别竞品提及还没做", self.monitor)

    def test_login_points_to_real_password_source(self):
        self.assertIn("team.local.bat", self.login)
        self.assertNotIn("终端打印的提示", self.login, "run.py 根本不打印密码")

    def test_update_waits_for_grace_before_health_poll(self):
        self.assertIn("graceMs", self.update, "更新页没等过 worker 宽限期就轮询")
        self.assertIn("healthyStreak", self.update, "单次健康检查不该触发刷新")

    def test_readme_matches_start_scripts(self):
        self.assertIn("start-team.bat", self.readme)
        self.assertNotIn("baijiahao_check.py", self.readme, "README 仍指向已删除的百家号 API 脚本")

    def test_channel_platform_list_not_from_existing_accounts(self):
        """删光某平台账号后必须还能加回来（2026-12-01 审查）。

        后端白名单和前端下拉若都从「库里已有账号」推导，就会形成死锁。
        """
        app_src = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")
        studio = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        self.assertIn("available_platforms", app_src, "渠道列表没下发静态平台清单")
        self.assertIn("CHANNEL_SUPPORT.get(platform_key)", app_src, "建号白名单没用静态清单")
        self.assertNotIn("SELECT platform_name FROM channel_account", app_src, "白名单仍依赖已有账号")
        self.assertIn("state.availablePlatforms", studio, "前端下拉没用后端下发的平台清单")

    def test_publish_poll_does_not_rewrite_editor(self):
        """发布轮询不能重绘编辑器，否则覆盖用户未保存的正文（2026-12-01 审查）。"""
        import re

        studio = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
        block = re.search(r"async function pollArticleUntilSettled\(\) \{(.*?)\n\}", studio, re.S)
        self.assertIsNotNone(block, "找不到发布轮询函数")
        body = block.group(1)
        self.assertNotIn("selectArticle", body, "轮询调了 selectArticle，会重绘编辑器")
        self.assertNotIn("renderEditor", body, "轮询调了 renderEditor，会覆盖正文")
        self.assertIn("/articles/", body, "轮询应只拉文章状态")

    def test_home_assistant_follows_tracker_switch(self):
        """首页切换监控对象后，助手必须同步对象并清掉旧对话（2026-12-01 审查）。"""
        index = (PROJECT_ROOT / "frontend" / "static" / "index.html").read_text(encoding="utf-8")
        ui = (PROJECT_ROOT / "frontend" / "static" / "assistant-ui.js").read_text(encoding="utf-8")
        self.assertIn("homeAssistant.setTracker(state.tracker)", index)
        self.assertIn("setTracker: function (id)", ui, "助手没有同步对象的方法")
        self.assertIn("messages = []", ui, "切换对象应清掉旧对象对话，避免串味")

    def test_publish_lock_dedupes_and_releases_on_error(self):
        """同平台多账号不该自己锁自己；入队异常必须归还锁（2026-12-01 审查）。"""
        app_src = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")
        publish_block = app_src[app_src.index("async def publish_article"):app_src.index("async def meta_channels")]
        self.assertIn("not in keys", publish_block, "拿锁前没按 platform_key 去重")
        self.assertIn("except Exception:", publish_block, "入队异常没有兜底")
        self.assertIn("locked_keys.clear()", publish_block, "异常后锁没归还")

    def test_all_metric_queries_respect_active_question_set(self):
        """切到空问题集后，所有指标查询都要归零，不能有的 0 有的旧值（2026-12-01 审查）。"""
        src = (PROJECT_ROOT / "backend" / "src" / "geo" / "repositories" / "sqlite_repository.py").read_text(encoding="utf-8")
        for name in ("window_counts", "competitor_ranking_rows", "competitor_cooccurrence_rows",
                     "sentiment_by_model_rows", "channel_sample_rows"):
            start = src.index(f"def {name}(")
            end = src.find("\ndef ", start + 1)
            block = src[start:end if end > 0 else len(src)]
            self.assertIn("active_question_clause", block, f"{name} 没挂生效问题集谓词")

    def test_medium_audit_fixes_hold(self):
        """第二轮审查的中等项：500 不回显异常、键盘可达、变量有定义、搜索词入 URL。"""
        root = PROJECT_ROOT / "frontend" / "static"
        app_src = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")
        tasks = (root / "tasks.html").read_text(encoding="utf-8")
        insight = (root / "insight.html").read_text(encoding="utf-8")
        settings = (root / "settings.html").read_text(encoding="utf-8")
        theme = (root / "theme.css").read_text(encoding="utf-8")
        self.assertIn('"message": "服务内部错误', app_src, "500 仍回显异常详情")
        self.assertNotIn('"message": str(exc)', app_src)
        self.assertIn('class="kcard" role="button" tabindex="0"', tasks, "看板卡片键盘不可达")
        self.assertIn('if (e.key === "Enter"', tasks, "卡片没有键盘事件")
        self.assertIn("spark._resize", insight, "趋势图每次查询都加监听，会累积")
        self.assertIn('url.searchParams.set("q", state.q)', tasks, "搜索词没进 URL")
        self.assertIn("ALIAS_TYPE", settings, "别名类型文案两页不一致")
        # 用到的变量必须在唯一色板文件里有定义（site 的字体栈除外）
        for var in ("--panel", "--text-strong", "--text-body", "--muted"):
            self.assertIn(var + ":", theme, f"色板缺 {var}")


class StudioClientSwitchContractTest(unittest.TestCase):
    """客户切换栏：生成必须落到当前选中对象，不能写死演示律所。

    2026-12-01：库里有教培/GEO服务/律所等多个客户，工作室却把 TRACKER 写死成
    辽宁辽征律所——所有文章都给律所生成，别的客户永远没稿。后端 prompt 本来就
    按对象资料动态取，卡点只在前端常量。这里守住切换链路不被回退。
    """

    @classmethod
    def setUpClass(cls):
        cls.html = STUDIO.read_text(encoding="utf-8")

    def test_client_switch_exists(self):
        self.assertIn('id="trackerSwitch"', self.html, "顶部缺成稿客户下拉")
        self.assertIn("成稿客户", self.html, "下拉缺可见标签")
        self.assertIn('for="trackerSwitch"', self.html, "label 未关联下拉（可访问性）")

    def test_tracker_is_mutable(self):
        self.assertIn("let TRACKER =", self.html, "TRACKER 又变成不可切换的常量了")
        self.assertNotIn("const TRACKER =", self.html)

    def test_switch_resets_question_cache_and_current_article(self):
        # 切客户不清缓存/文章会串对象：问题下拉还是旧客户的，编辑器里
        # 还是旧客户的稿子，用户以为在给新客户写。
        switch = self.html[self.html.index("async function switchTracker"):]
        switch = switch[:switch.index("\n}\n") + 3]
        self.assertIn("TRACKER = id", switch, "切换没更新当前对象")
        self.assertIn("questionOptionsLoaded = false", switch, "切换没重拉问题列表")
        self.assertIn("state.articleId = null", switch, "切换没清空当前文章")
        self.assertIn('url.searchParams.set("tracker", id)', switch, "切换没同步 URL")

    def test_all_generate_calls_use_current_tracker(self):
        # 三个生成/新建入口都必须走变量 TRACKER（跟着下拉走），不能出现写死的演示 ID。
        self.assertEqual(self.html.count('"/trackers/" + TRACKER + "/articles'),
                         4, "生成/新建入口没全部跟随当前对象")
        self.assertNotIn('"/trackers/11111111-1111-1111-1111-111111111111/articles', self.html)

    def test_dropdown_filled_from_trackers_api(self):
        label_fn = self.html[self.html.index("async function loadTrackerLabel"):]
        label_fn = label_fn[:label_fn.index("\n}\n") + 3]
        self.assertIn('api("/trackers")', label_fn, "下拉选项不是从真实对象列表来")
        self.assertIn("sel.value = TRACKER", label_fn, "当前对象没被选中")
        self.assertIn("sameSet", label_fn, "切换客户时重建了整个下拉（抽搐）")
        self.assertIn("isDemoTracker(t)", label_fn, "下拉没用共享的演示判定")
        demo_fn = self.html[self.html.index("function isDemoTracker"):]
        demo_fn = demo_fn[:demo_fn.index("\n}\n") + 3]
        self.assertIn("cfg.service && cfg.service.package", demo_fn, "演示标记没从对象资料读，写死了 ID")

    def test_article_list_scoped_to_current_client_by_default(self):
        # 切换客户后列表不该还堆着别的客户的草稿——默认只显示当前客户，
        # 同时保留「全部客户」开关给运营做全局对比（之前专门做的能力）。
        self.assertIn('id="articleScope"', self.html, "缺文章范围开关")
        self.assertIn('articleScope: "current"', self.html, "默认不是当前客户")
        render = self.html[self.html.index("function renderGroupedArticles"):]
        render = render[:render.index("\n}\n") + 3]
        self.assertIn("onlyCurrent", render, "渲染没按范围过滤")
        self.assertIn("c.tracker_id !== TRACKER", render, "没按当前客户过滤")
        self.assertIn('"当前客户" : "全部客户"', render, "范围文案没区分当前/全部")
        self.assertIn('state.articleScope = this.value', self.html, "范围开关没接线")

    def test_filter_is_in_the_effective_renderer(self):
        # 页面上有两套列表渲染：renderGroupedArticles（客户分组）和 renderArticleBar
        # （分页表格）。selectArticle 调后者，它才是用户实际看到的——过滤必须落在
        # 后者，只改前者是死代码（2026-12-01 我踩过：用户说"还是全部出来"）。
        self.assertIn("function visibleArticles()", self.html, "缺生效渲染器的过滤函数")
        view = self.html[self.html.index("function renderArticleBar()"):]
        view = view[:view.index("\n}\n") + 3]
        self.assertIn("visibleArticles()", view, "生效的分页列表没有按客户过滤")
        # 后端 grouped 接口必须给文章项带 tracker_id，前端才能按文章过滤
        repo = (PROJECT_ROOT / "backend" / "src" / "geo" / "repositories" / "sqlite_repository.py").read_text(encoding="utf-8")
        grouped = repo[repo.index("def list_articles_grouped"):]
        grouped = grouped[:grouped.index("\ndef ") + 1 if grouped.index("\ndef ") > 0 else len(grouped)]
        self.assertIn('item["tracker_id"]', grouped, "后端没保留文章的 tracker_id 字段")

    def test_no_cross_client_article_fallback(self):
        # 切到没稿的客户时，load() 不能回退加载全局第一篇（别的客户的稿），
        # 否则编辑器显示 A 客户文章、用户却在给 B 客户写——保存即串对象。
        self.assertIn("function clearEditor()", self.html, "缺清编辑器函数")
        load_fn = self.html[self.html.index("async function load()"):]
        load_fn = load_fn[:load_fn.index("\n}\n") + 3]
        self.assertIn("clearEditor()", load_fn, "当前客户无稿时没清空编辑器")
        self.assertNotIn("state.articles[0]", load_fn, "仍在回退到全局第一篇（串客户）")
        self.assertIn("c.tracker_id === TRACKER", load_fn, "没有按当前客户取稿")


if __name__ == "__main__":
    unittest.main()
