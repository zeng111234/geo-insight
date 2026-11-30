"""侧栏菜单 = 产品契约（决策 009 逐字对齐参考系统）。

这条测试存在的理由：菜单是唯一一处「改了没人会发现」的地方。
把 5 个分组 12 个入口写死成期望值，谁动了菜单或改了名，测试立刻红，
而且 diff 里能直接看出少了哪一项——比对着截图比对可靠。

不要为了让它变绿去改 EXPECTED，先确认参考系统里是不是真有这个菜单项。
"""

import unittest

from geo.api import nav


# (分组, [(菜单文案, 路径)])，顺序即渲染顺序
EXPECTED = [
    ("工作台", [("首页", "/"), ("问题监控", "/monitor"), ("AI 舆情", "/insight")]),
    (
        "优化执行",
        [
            ("优化机会", "/opportunities"),
            ("优化任务", "/tasks"),
            ("内容工作室", "/studio"),
            ("任务发布", "/publish"),
        ],
    ),
    ("分析报告", [("报告中心", "/reports")]),
    ("品牌资产", [("品牌资产", "/assets")]),
    ("探索工具", [("行业信源分布", "/sources")]),
]


class NavContractTest(unittest.TestCase):
    def test_groups_and_labels_match_reference(self):
        actual = [
            (group, [(label, href) for _key, label, href, _icon in items])
            for group, items in nav.NAV_GROUPS
        ]
        self.assertEqual(actual, EXPECTED)

    def test_settings_is_not_a_menu_item(self):
        """配置页不在侧栏（参考系统也没有），只能从对象头或左栏「新建」进。"""
        html = nav.render_sidebar("monitor")
        self.assertNotIn('href="/settings"', html)

    def test_settings_page_still_highlights_monitor(self):
        """进 /settings 时侧栏高亮必须落在「问题监控」，否则用户看不出自己在哪。

        路由里 active 传的是 monitor（app.py 的 _page 调用），这里守的是这个约定。
        """
        html = nav.render_sidebar("monitor")
        self.assertIn('aria-current="page"', html)
        # 高亮的那一项必须是 /monitor，不能是别的
        idx = html.index('aria-current="page"')
        self.assertIn('href="/monitor"', html[max(0, idx - 120):idx])

    def test_every_menu_href_is_unique(self):
        hrefs = [href for _g, items in nav.NAV_GROUPS for _k, _l, href, _i in items]
        self.assertEqual(len(hrefs), len(set(hrefs)), f"菜单路径重复: {hrefs}")

    def test_a3_global_bar_injected_once(self):
        """A3 壳：公共顶栏脚本插到 </body> 前，且重复注入不会产生两份。"""
        html = "<html><body><main>x</main></body></html>"
        once = nav.inject_global_bar(html)
        self.assertIn(nav.GLOBAL_BAR_SCRIPT, once)
        self.assertLess(once.index(nav.GLOBAL_BAR_SCRIPT), once.index("</body>"))
        twice = nav.inject_global_bar(once)
        self.assertEqual(twice.count(nav.GLOBAL_BAR_SCRIPT), 1)

    def test_a3_excludes_print_and_detail_pages(self):
        """打印/详情页不注入交互按钮——那些页要的是干净的可打印视图。"""
        self.assertEqual(nav.NO_GLOBAL_BAR, {"report.html", "pilot.html", "answer.html"})
        self.assertNotIn("index.html", nav.NO_GLOBAL_BAR)  # 首页要有徽章
        self.assertNotIn("monitor.html", nav.NO_GLOBAL_BAR)


class SidebarInjectionTest(unittest.TestCase):
    """inject_sidebar 只能替换导航侧栏，不能误伤其它 <aside>。

    历史 bug：正则写成 <aside\\b[^>]*>.*?</aside>，匹配页面上任何 aside。
    tasks.html 的右侧抽屉 <aside class="drawer" id="drawer"> 被整块换成了侧栏，
    id="drawer"/"drawerClose" 从 DOM 消失 → 页面脚本 $("drawerClose")
    .addEventListener 抛 TypeError → 整页 JS 停摆，看板永远停在「加载中…」。
    """

    def test_drawer_aside_is_not_treated_as_sidebar(self):
        html = (
            '<html><body><div class="shell">'
            '<aside class="drawer" id="drawer"><button id="drawerClose">x</button></aside>'
            "</div></body></html>"
        )
        out = nav.inject_sidebar(html, "tasks")
        self.assertIn('id="drawer"', out, "抽屉被当成侧栏替换掉了")
        self.assertIn('id="drawerClose"', out)
        self.assertIn("class=\"side", out, "侧栏没插进来")

    def test_nav_aside_is_replaced(self):
        html = '<html><body><div class="shell"><aside class="side">旧导航</aside></div></body></html>'
        out = nav.inject_sidebar(html, "monitor")
        self.assertNotIn("旧导航", out)
        self.assertIn('href="/monitor"', out)

    def test_classless_aside_is_treated_as_legacy_sidebar(self):
        """无 class 的 <aside> 是历史页面写法，仍应被替换。"""
        html = '<html><body><aside>旧导航</aside></body></html>'
        out = nav.inject_sidebar(html, "monitor")
        self.assertNotIn("旧导航", out)
        self.assertIn('href="/monitor"', out)

    def test_side_no_print_still_replaced(self):
        html = '<html><body><aside class="side no-print">旧导航</aside></body></html>'
        out = nav.inject_sidebar(html, "monitor")
        self.assertNotIn("旧导航", out)

    def test_drawer_survives_alongside_nav_aside(self):
        """同页既有导航 aside 又有抽屉时，只换前者、保留后者。"""
        html = (
            '<html><body><div class="shell">'
            '<aside class="side">旧导航</aside>'
            '<aside class="drawer" id="drawer"><button id="drawerClose">x</button></aside>'
            "</div></body></html>"
        )
        out = nav.inject_sidebar(html, "monitor")
        self.assertNotIn("旧导航", out)
        self.assertIn('id="drawerClose"', out)

    def test_real_tasks_page_keeps_drawer(self):
        """用真实页面回归：tasks.html 的抽屉元素必须还在（这次 bug 的现场）。"""
        from pathlib import Path

        page = Path(__file__).resolve().parents[3] / "frontend" / "static" / "tasks.html"
        if not page.is_file():
            self.skipTest("tasks.html 不存在")
        html = page.read_text(encoding="utf-8")
        out = nav.inject_sidebar(html, "tasks")
        self.assertIn('id="drawer"', out)
        self.assertIn('id="drawerClose"', out)
        self.assertIn('id="scrim"', out)


if __name__ == "__main__":
    unittest.main()
