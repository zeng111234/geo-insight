"""任务页「绑定已有文章」兜底入口的源码契约。

背景：工作室建稿后回写任务失败时，提示语让用户「在任务页手动绑定」，
但任务页原本没有这个入口——稿子建好了，任务永远停在待写。这里把它固化成契约。
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TASKS_HTML = (ROOT / "frontend" / "static" / "tasks.html").read_text(encoding="utf-8")
STUDIO_JS = (ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
APP_PY = (ROOT / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")


class TaskArticleBindContract(unittest.TestCase):
    def test_task_page_has_manual_bind_control(self):
        self.assertIn('id="bindArticle"', TASKS_HTML, "任务页缺文章下拉")
        self.assertIn('id="bindArticleBtn"', TASKS_HTML, "任务页缺绑定按钮")
        self.assertIn("绑定已有文章", TASKS_HTML, "按钮文案缺失")

    def test_bind_calls_existing_attach_api(self):
        self.assertIn(
            '"/tasks/" + encodeURIComponent(t.id) + "/article"',
            TASKS_HTML,
            "绑定没调现成的 attach 接口",
        )
        self.assertIn("{ article_id: articleId }", TASKS_HTML, "请求体字段不对")

    def test_bind_loads_articles_from_same_tracker(self):
        self.assertIn(
            '"/trackers/" + encodeURIComponent(state.tracker) + "/articles"',
            TASKS_HTML,
            "文章列表没按当前对象取",
        )

    def test_bind_only_in_no_article_branch(self):
        # 有稿时该走「去工作室」，不应再出现绑定入口造成重复挂稿的错觉
        pos_btn = TASKS_HTML.find('id="bindArticleBtn"')
        pos_no_article = TASKS_HTML.find("还没有稿子")
        self.assertGreater(pos_btn, 0, "绑定按钮不存在")
        self.assertGreater(pos_no_article, 0, "无稿分支不存在")
        self.assertGreater(pos_btn, pos_no_article, "绑定按钮没有放在无稿分支")

    def test_studio_failure_hint_matches_real_capability(self):
        # 失败提示说「可在任务页手动绑定」，任务页必须真有这个能力
        self.assertIn("可在任务页手动绑定", STUDIO_JS, "工作室提示语变了，需同步核对")
        self.assertIn('id="bindArticleBtn"', TASKS_HTML, "提示语承诺的能力在未实现")

    def test_attach_endpoint_registered(self):
        self.assertIn("task_attach_article", APP_PY, "后端 attach 接口不存在")
        self.assertIn('/tasks/{{task_id}}/article"', APP_PY, "attach 路由没注册")


if __name__ == "__main__":
    unittest.main()
