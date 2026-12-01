"""内容工作室布局契约（守 studio.html 源码接线）。

用户反馈：文章几百个堆 chip 泡泡不行；发布通道太臃肿。
改法：文章列表紧凑表格行（标题|状态|更新时间|发布，保留 .chip/.tag 兼容筛选 E2E
与契约）；发布通道分步折叠——默认只显已连接可发布渠道，添加账号/未连接/长说明
收进「管理渠道」details。渠道 DOM 仍全在 #channels 内（multichannelcheck 依赖全量计数）。

独立文件，不碰隔壁在途的 test_ui_contract.py。
"""
import unittest

from geo.settings import PROJECT_ROOT

HTML = (PROJECT_ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")


class StudioLayoutTest(unittest.TestCase):
    def test_article_table_head_and_four_columns(self):
        """文章列表有表头4列，每篇渲染成 4 列行，不是纯泡泡。"""
        self.assertIn('class="article-th"', HTML, "缺表头行")
        self.assertIn("<span>标题</span><span>状态</span><span>更新时间</span><span>发布</span>", HTML)
        self.assertIn('class="article-title"', HTML, "标题列缺")
        self.assertIn("article-cell-muted", HTML)
        # 行仍是 chip（兼容筛选 E2E + 契约），但带 4 列
        self.assertIn("function articleChip", HTML)
        self.assertIn("slice.map((a) => articleChip(a, false))", HTML)
        self.assertIn('class="chip\' + on + \'" data-id=', HTML)

    def test_article_row_grid_css(self):
        """行用 grid 布局（表格形态），不是圆角胶囊。"""
        self.assertIn("grid-template-columns: minmax(0, 1fr) 76px 140px 72px", HTML)
        self.assertIn(".article-chips .chip { width: 100%", HTML)
        self.assertIn("border-radius: 0;", HTML)
        self.assertIn(".article-th, .article-chips .chip { display: grid", HTML)

    def test_publish_channel_fold(self):
        """发布通道：管理区 details 折叠，未连接渠道默认隐藏、展开后全显。"""
        self.assertIn('class="channel-manage" id="channelManage"', HTML)
        self.assertIn("管理渠道与账号", HTML)
        self.assertIn('#channels .channel:not(.is-ready) { display: none; }', HTML)
        self.assertIn("#channels.show-all .channel { display: grid; }", HTML)
        # details toggle 控制 show-all
        self.assertIn('manage.addEventListener("toggle"', HTML)
        self.assertIn('$("channels").classList.toggle("show-all", manage.open)', HTML)

    def test_channel_grouped_by_platform_with_account_pick(self):
        """按平台分组：一平台一行 + 账号下拉选哪个发；.channel 类名保留兼容计数。"""
        self.assertIn('id="channels"', HTML)
        self.assertIn("function groupChannelsByPlatform", HTML)
        self.assertIn("groupChannelsByPlatform().size", HTML)
        self.assertIn('Array.from(groups.entries()).map(([key, accts]) =>', HTML)
        # 每个平台行带 .channel 类（E2E 计数兼容）与平台标记
        self.assertIn('class="channel\' + (connected ? " is-ready" : "") + \'" data-platform=', HTML)
        self.assertIn('class="account-pick" data-platform=', HTML)
        self.assertIn("state.accountPick", HTML)  # 记住下拉选择
        # 添加账号按钮 id 不变（multichannelcheck / addChannelAccount 依赖）
        self.assertIn('id="addAccountBtn"', HTML)
        self.assertIn('id="addAccountPlatform"', HTML)

    def test_article_page_size_ten(self):
        """用户要 10 个一页然后选页。"""
        self.assertIn("const ARTICLE_PAGE_SIZE = 10;", HTML)

    def test_long_check_note_shortened(self):
        """检测附注长 URL 只取域名、长文本截断，按钮不换行。"""
        self.assertIn("function shortenCheckNote", HTML)
        self.assertIn('s = "URL: " + m[1]', HTML)          # 只留域名丢 token
        self.assertIn("s.slice(0, 24)", HTML)              # 截断
        self.assertIn("white-space: nowrap;", HTML)
        # 附注不再占行高：全文放 title，DOM 保留给 E2E 计数
        self.assertIn(".channel .article-cell-muted { display: none; }", HTML)
        self.assertIn('class="name" title="', HTML)

    def test_publish_channels_are_compact_rows(self):
        """一行一个平台：不能退回多列卡片，否则文本列被挤到逐字竖排。"""
        self.assertIn("grid-template-columns: 20px minmax(0, 1fr) auto;", HTML)
        self.assertIn("justify-content: flex-end; white-space: nowrap;", HTML)

    def test_publish_button_still_visible(self):
        """发布按钮与状态提示不在折叠区内，默认可见。"""
        self.assertIn('id="publishBtn"', HTML)
        self.assertIn('id="publishState"', HTML)

    def test_ai_generate_button_on_top_bar(self):
        """AI 生成不能藏在「新建文章」二级面板里——顶部要有一键入口。"""
        self.assertIn('id="aiGenerateTop"', HTML, "顶部缺 AI 生成按钮")
        self.assertIn("✦ AI 生成文章", HTML, "顶部按钮文案不对")
        self.assertIn(
            '$("aiGenerateTop").addEventListener',
            HTML,
            "顶部按钮没绑事件",
        )
        self.assertIn("ensureQuestions()", HTML, "一键生成前没确保问题列表已加载")

    def test_markdown_editor_has_preview_pane(self):
        """正文编辑器有 markdown 预览，但默认收起——一直双栏会压掉一半写作空间。"""
        self.assertIn('class="md-editor"', HTML, "缺编辑器容器")
        self.assertIn('id="bodyPreview"', HTML, "缺预览容器")
        self.assertIn('class="md-preview"', HTML, "缺预览样式")
        # 预览必须复用公共 renderMd，不要自己再写一套解析
        self.assertIn('src="/static/markdown.js"', HTML, "没引入公共 markdown 渲染")
        self.assertIn("renderMd(text)", HTML, "预览没走 renderMd")
        # 输入时刷新预览
        self.assertIn('$("body").addEventListener("input"', HTML)

    def test_preview_collapsed_by_default(self):
        """用户反馈：实时预览占掉一半宽度，正文可写区域太小。

        改成默认单栏、勾「预览」才双栏；关着时不渲染，省掉每次按键的解析。
        """
        self.assertIn('id="previewToggle"', HTML, "缺预览开关")
        self.assertIn('class="md-toggle"', HTML, "缺开关样式")
        # 默认单栏
        self.assertIn(".md-editor { display: grid; grid-template-columns: minmax(0, 1fr);", HTML,
                      "默认必须是单栏")
        # 勾选后才双栏
        self.assertIn(".md-editor.show-preview { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);", HTML)
        # 关着时预览不占位
        self.assertIn(".md-editor .md-preview { display: none; }", HTML)
        self.assertIn(".md-editor.show-preview .md-preview { display: block; }", HTML)
        # 关着时不渲染（提前 return）
        self.assertIn("if (!previewOn()) return;", HTML)
        # 开关绑了事件
        self.assertIn('$("previewToggle").addEventListener("change", togglePreview)', HTML)
        # 旧的强制窄屏叠栏规则要删掉，否则和开关打架
        self.assertNotIn("@media (max-width: 1180px) { .md-editor", HTML)

    def test_style_picker_present(self):
        """风格模板要在 UI 上可选，否则后端能力没人用得到。"""
        self.assertIn('id="aiStyle"', HTML, "缺风格选择器")
        for style in ("qa_deep", "myth_busting", "checklist", "case_story"):
            self.assertIn(f'value="{style}"', HTML, f"缺风格选项 {style}")
        # 选中的风格要真发给后端
        self.assertIn('style: ($("aiStyle") && $("aiStyle").value)', HTML)

    def test_title_candidates_clickable(self):
        """AI 给多个标题候选，点一下就换。"""
        self.assertIn('id="titleCandidates"', HTML, "缺标题候选容器")
        self.assertIn("function renderTitleCandidates", HTML)
        self.assertIn('data-title="', HTML)
        self.assertIn("state.titleCandidates", HTML)

    def test_title_pick_auto_saves(self):
        """点标题候选要立即保存——只改输入框的话，切走文章再回来标题就丢了。"""
        self.assertIn("async function saveCurrentDraft", HTML)
        # 候选点击处理器里要真的调用保存，不能只改 input.value
        self.assertIn("saveCurrentDraft(true)", HTML)
        self.assertIn('$("titleCandidates").addEventListener', HTML)

    def test_batch_generate_ui(self):
        """批量生成：多选问题 + 一次提交 + 如实回报部分失败。"""
        self.assertIn('id="batchToggle"', HTML)
        self.assertIn('id="batchQuestions"', HTML)
        self.assertIn('id="batchGenerate"', HTML)
        self.assertIn("/articles/generate-batch", HTML)
        self.assertIn("input:checked", HTML, "批量要读勾选的问题")
        self.assertIn("result.succeeded", HTML, "要如实回报成功/失败数")

    def test_articles_grouped_by_client(self):
        """文章按客户公司分区块，不再一股脑堆在一个列表里。

        用户反馈：内容工作室要跟客户公司搭边分类。原来一次只绑一个 tracker，
        19 个客户各看各的，没有一处能看到全局分布。
        """
        self.assertIn("function renderGroupedArticles", HTML, "缺按客户分组渲染")
        self.assertIn("function clientBlock", HTML, "缺客户块渲染")
        self.assertIn('api("/articles/grouped")', HTML, "没调分组接口")
        self.assertIn('class="client-groups"', HTML, "缺分组容器")
        self.assertIn('class="client-block', HTML, "缺客户块样式")
        self.assertIn("state.clients", HTML)

    def test_empty_clients_are_listed_with_zero(self):
        """空客户也要列出来并标 0 篇——「还没开工」本身就是运营要看的信息。"""
        self.assertIn("client-zero", HTML)
        self.assertIn("0 篇", HTML)
        self.assertIn("is-empty", HTML)
        # 空客户不渲染文章表头（没内容可列），但块本身必须在
        self.assertIn("open && !empty", HTML)

    def test_client_block_shows_industry(self):
        """客户块要带行业标签，方便按行业归类看。"""
        self.assertIn("client-industry", HTML)
        self.assertIn("esc(c.industry)", HTML)
        self.assertIn('id="industryFilter"', HTML, "缺行业筛选下拉")
        self.assertIn("function renderIndustryFilter", HTML)
        # 行业选项从真实数据生成，不写死
        self.assertIn("new Set(state.clients.map", HTML)
        self.assertIn("全部行业", HTML)

    def test_client_block_collapsible(self):
        """客户块可折叠：19 个客户全展开太长。"""
        self.assertIn("expandedClients", HTML)
        self.assertIn("data-toggle=", HTML)
        self.assertIn("client-arrow", HTML)

    def test_search_matches_client_industry_and_title(self):
        """搜索要能命中客户名、行业、标题三种，否则找不到那个客户。"""
        self.assertIn('placeholder="搜索客户、行业或标题"', HTML)
        self.assertIn('c.industry || "").toLowerCase().includes(q)', HTML)
        # 搜索命中时自动展开客户块，否则搜到了却看不见内容
        self.assertIn("state.expandedClients.add(c.tracker_id)", HTML)

    def test_new_article_refreshes_grouped_list(self):
        """新建/AI 生成/批量生成后必须重拉分组数据，否则新稿不出现在客户块里。"""
        self.assertIn("async function reloadGrouped", HTML)
        self.assertGreaterEqual(HTML.count("await reloadGrouped()"), 3,
                                "新建、AI 生成、批量生成三条路径都要刷新分组")

    def test_stage_soft_gate_confirm_flow(self):
        """六阶段是软门槛：不满足时提醒，用户确认后照常推进。

        原来连点 6 次就「全部完成」，事实一条没核实、也没发布。
        但不能改成硬拦，也不能用 confirm 弹窗（用户明确嫌确认框烦）——
        改成在阶段条下方摊开提醒 + 一个「仍然标记完成」按钮。
        """
        self.assertIn("needs_confirm", HTML, "前端没处理软门槛返回")
        self.assertIn("function renderStageWarnings", HTML, "缺提醒渲染")
        self.assertIn('id="stageWarn"', HTML, "缺提醒容器")
        self.assertIn('id="stageForce"', HTML, "缺「仍然标记完成」按钮")
        self.assertIn('id="stageStay"', HTML, "缺「先留在这步」按钮")
        self.assertIn("confirm: true", HTML, "确认后没带 confirm 重提交")
        # 关键：不能用阻塞式弹窗
        self.assertNotIn("window.confirm", HTML, "软门槛不该用 confirm 弹窗")

    def test_fact_manual_entry_present(self):
        """手写文章要能自己补事实，否则审核那一步永远没东西可审。"""
        self.assertIn('id="newFactClaim"', HTML, "缺事实内容输入框")
        self.assertIn('id="newFactSource"', HTML, "缺来源输入框")
        self.assertIn('id="addFact"', HTML, "缺添加按钮")
        self.assertIn("async function addFact", HTML)
        self.assertIn('api("/articles/" + state.articleId + "/facts"', HTML)
        # 空事实不该提交
        self.assertIn('if (!claim) { toast("先填事实内容"', HTML)

    def test_fact_delete_present(self):
        """手输错了要能撤掉，否则只能留脏数据。"""
        self.assertIn("data-del-fact", HTML)
        self.assertIn("async function deleteFact", HTML)
        self.assertIn('method: "DELETE"', HTML)

    def test_fact_adder_visible_even_with_no_facts(self):
        """没有事实时也要显示录入区——这正是最需要补录的场景。"""
        # adder 在 !facts.length 分支之前构造，两个分支都插入
        self.assertIn("const adder =", HTML)
        self.assertIn("if (!facts.length) {", HTML)
        self.assertIn("$(\"facts\").innerHTML = adder +", HTML)


if __name__ == "__main__":
    unittest.main()
