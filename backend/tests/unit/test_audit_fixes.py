"""全站审查发现的三处真 bug 的源码契约。

1. 客户资料页碎图：DB 记录指向的磁盘文件可能丢失，接口要标 file_exists，
   清单只数真存在的文件；前端不能无条件塞 <img>。
2. AI 舆情页情感列「正面 —」：后端 sentiment_distribution 直接给
   {pos,neu,neg,status}，前端多取了一层 distribution。
3. 内容工作室写死品牌名：初始 HTML 不能写死具体客户名。
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ASSET_REPO = (ROOT / "backend" / "src" / "geo" / "repositories" / "asset_repository.py").read_text(encoding="utf-8")
FILES_HTML = (ROOT / "frontend" / "static" / "files.html").read_text(encoding="utf-8")
INSIGHT_HTML = (ROOT / "frontend" / "static" / "insight.html").read_text(encoding="utf-8")
STUDIO_HTML = (ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")


class AuditFixContract(unittest.TestCase):
    # --- 1. 客户资料碎图 ---
    def test_asset_repo_reports_file_existence(self):
        self.assertIn('d["file_exists"]', ASSET_REPO, "资产接口没标注文件是否存在")

    def test_checklist_counts_only_existing_files(self):
        self.assertIn("path_for(r[\"filename\"]).is_file()", ASSET_REPO, "达标清单没校验文件存在")

    def test_frontend_handles_missing_file(self):
        self.assertIn("file_exists === false", FILES_HTML, "前端没处理文件缺失")
        self.assertIn("文件缺失", FILES_HTML, "缺文件提示文案不存在")

    def test_frontend_not_always_img(self):
        # 碎图根因：无条件 <img src=...>。缺失时应走占位分支，不再直接塞 img。
        self.assertIn("var thumb = a.file_exists === false", FILES_HTML, "缩略图没做缺失分支")

    # --- 2. AI 舆情情感列 ---
    def test_sentiment_no_extra_distribution_layer(self):
        self.assertNotIn("s.distribution", INSIGHT_HTML, "情感列还在多取一层 distribution")
        self.assertIn("s.pos", INSIGHT_HTML, "情感列没直接读 pos")
        self.assertIn("s.neu", INSIGHT_HTML, "情感列没显示中性")
        self.assertIn("s.neg", INSIGHT_HTML, "情感列没显示负面")

    def test_sentiment_cell_has_insufficient_branch(self):
        self.assertIn('s.status !== "ok"', INSIGHT_HTML, "情感列缺样本不足分支")

    # --- 3. 工作室写死品牌名 ---
    def test_studio_no_hardcoded_brand(self):
        for brand in ("辽宁辽征律师事务所", "辽宁勋证", "惠策"):
            self.assertNotIn(brand, STUDIO_HTML, f"工作室初始 HTML 写死了品牌名：{brand}")
        self.assertIn('id="trackerLabel">加载中', STUDIO_HTML, "品牌名没有中性占位")


if __name__ == "__main__":
    unittest.main()
