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


if __name__ == "__main__":
    unittest.main()
