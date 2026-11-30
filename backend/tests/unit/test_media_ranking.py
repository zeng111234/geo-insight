"""信源排行：媒体全量展示 + 可点击筛选 + 分页的源码与仓储契约。

三类回归此前都只能靠截图发现：
1. 后端写死 LIMIT 10，58 个媒体只显示 10 个；
2. 媒体行是死文本，点了没反应；
3. 明细接口不支持按媒体筛选，点选无法生效。
"""

import unittest

from geo.repositories import sqlite_repository as repo
from geo.settings import PROJECT_ROOT

SOURCES_HTML = PROJECT_ROOT / "frontend" / "static" / "sources.html"
REPO_PY = PROJECT_ROOT / "backend" / "src" / "geo" / "repositories" / "sqlite_repository.py"
APP_PY = PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py"


class MediaRankingContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = SOURCES_HTML.read_text(encoding="utf-8")
        cls.repo_src = REPO_PY.read_text(encoding="utf-8")
        cls.app_src = APP_PY.read_text(encoding="utf-8")

    def test_top_media_returns_all(self):
        """后端不能再 LIMIT 10——前端要全部展示再分页。"""
        self.assertIn("GROUP BY media_name ORDER BY count DESC\n            ", self.repo_src,
                      "top_media 可能还带 LIMIT；应返回全部媒体")
        # 明确断言 top_media 查询块里没有 LIMIT 10
        block = self.repo_src.split("top_media = [", 1)[1].split("for r in r:", 1)[0]
        self.assertNotIn("LIMIT 10", block, "top_media 仍写死 LIMIT 10")

    def test_detail_supports_media_filter(self):
        """明细接口与仓储都要支持 media 参数。"""
        self.assertIn("media=media,", self.app_src, "接口没把 media 传给仓储")
        self.assertIn('request.query_params.get("media")', self.app_src, "接口没读 media 参数")
        self.assertIn("media: str | None = None", self.repo_src, "仓储签名缺 media")
        self.assertIn("c.media_name = ? OR c.domain = ?", self.repo_src,
                      "media 筛选没同时匹配 media_name 与 domain")

    def test_media_rows_clickable(self):
        """媒体行要能点击，且带选中态。"""
        self.assertIn('class="media-row', self.html, "媒体行样式没了")
        self.assertIn("data-media=", self.html, "媒体行没带 data-media，点击无法识别")
        self.assertIn("media-row.on", self.html, "缺选中态样式")
        self.assertIn("state.media ===", self.html, "点击没切换选中媒体")
        self.assertIn("clearMedia", self.html, "缺清除筛选入口")

    def test_media_pagination(self):
        """媒体多时翻页，不能只显示一页；窄栏必须用紧凑页码条不能用会竖排的公共 pager。"""
        self.assertIn("MEDIA_PAGE_SIZE", self.html, "媒体分页常量缺失")
        self.assertIn('G.pagerInit("media", renderMedia)', self.html, "媒体分页没接上组件")
        self.assertIn("function mediaPager", self.html, "缺紧凑页码条函数")
        self.assertIn('class="pgnum', self.html, "页码按钮缺失")
        # 媒体排行不再用会竖排的公共 pagerNav
        self.assertNotIn('G.pagerNav("media"', self.html, "窄栏还在用公共 pager，会被挤成竖排")
        self.assertIn("#media .pager .pgnum.on", self.html, "缺当前页高亮样式")

    def test_urls_reset_on_media_change(self):
        """点媒体换筛选后，URL 明细必须回第 1 页，否则可能越界空列表。"""
        self.assertIn('G.pagerReset("urls")', self.html, "切换筛选没重置明细页码")


if __name__ == "__main__":
    unittest.main()
