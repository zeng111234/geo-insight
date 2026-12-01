"""发布器降封号措施的最小契约(2026-11-30)。

迁移自桌面 video 项目 + GitHub 主流做法。守三件事:
1. 反自动化启动参数跨平台生效;
2. 风控文案只检测、只暂停,不返回"可以发布"的假信号;
3. 拟人等待落在人类合理区间,且每次取新随机值。

明确不测、也不实现:验证码破解、代理池、Cookie 导出——这些是平台规则红线。
"""

import unittest
from unittest import mock

from geo.publishers import _base


class AntiDetectionArgsTest(unittest.TestCase):
    def test_args_cross_platform(self):
        for platform in ("win32", "darwin", "linux"):
            with mock.patch.object(_base.sys, "platform", platform):
                with mock.patch.dict(_base.os.environ, {"GEO_CHROME_SANDBOX": "1"}):
                    args = _base.chrome_args()
            self.assertIn("--disable-blink-features=AutomationControlled", args, platform)
            self.assertIn("--disable-infobars", args, platform)

    def test_init_script_covers_basic_fingerprints(self):
        script = _base.ANTI_DETECTION_INIT_SCRIPT
        for field in ("webdriver", "plugins", "languages"):
            self.assertIn(field, script, f"反检测脚本缺 {field}")

    def test_launch_injects_script_and_locale(self):
        fake_pw = mock.MagicMock()
        fake_ctx = fake_pw.chromium.launch_persistent_context.return_value
        with mock.patch.object(_base, "find_chrome", return_value=None):
            ctx = _base.launch(fake_pw, "test-channel", headless=True)
        self.assertIs(ctx, fake_ctx)
        kwargs = fake_pw.chromium.launch_persistent_context.call_args.kwargs
        self.assertEqual(kwargs.get("locale"), "zh-CN")
        self.assertEqual(kwargs.get("timezone_id"), "Asia/Shanghai")
        fake_ctx.add_init_script.assert_called_once_with(_base.ANTI_DETECTION_INIT_SCRIPT)


class RiskMarkerTest(unittest.TestCase):
    def test_detects_verification_and_rate_markers(self):
        for text in ("请完成安全验证", "操作频繁,请稍后再试", "请拖动滑块", "发布频繁"):
            self.assertIsNotNone(_base.has_risk_marker(text), text)

    def test_clean_text_returns_none(self):
        self.assertIsNone(_base.has_risk_marker("文章已保存为草稿"))

    def test_only_detects_does_not_interact(self):
        """风控标记必须是纯字符串检测——工具里不该出现点验证码的行为。"""
        import inspect

        src = inspect.getsource(_base.has_risk_marker)
        for forbidden in ("click", "drag", "type(", "fill("):
            self.assertNotIn(forbidden, src, f"风控检测不应交互: {forbidden}")


class HumanPauseTest(unittest.TestCase):
    def test_pause_within_human_range(self):
        delays = []
        page = mock.MagicMock()
        page.wait_for_timeout.side_effect = lambda ms: delays.append(ms)
        for _ in range(8):
            _base.human_pause(page, 800, 2500)
        self.assertTrue(all(800 <= d <= 2500 for d in delays), delays)
        self.assertGreater(len(set(delays)), 1, "每次延时应取新随机值,固定间隔也是自动化特征")

    def test_pause_respects_degenerate_range(self):
        page = mock.MagicMock()
        _base.human_pause(page, 300, 300)
        page.wait_for_timeout.assert_called_once_with(300)


class BaijiahaoIntegrationContractTest(unittest.TestCase):
    """反爬工具定义了不算数——发布器必须真的调用。"""

    def test_publisher_wires_risk_gate_and_human_pause(self):
        import inspect
        from pathlib import Path

        from geo.publishers import baijiahao

        src = inspect.getsource(baijiahao.publish_draft)
        self.assertIn("has_risk_marker", src, "发布前没做风控检测")
        self.assertIn("human_pause", src, "关键动作间没有拟人等待")
        self.assertIn('"blocked"', src, "命中风控必须返回 blocked 停手，不是继续发")
        # 红线：发布器里不该有验证码交互或 Cookie 导出
        self.assertNotIn("captcha", src.lower(), "不该碰验证码")
        for forbidden in ("add_cookies", "export_cookies"):
            self.assertNotIn(forbidden, src, f"不该导出/注入 Cookie: {forbidden}")

    def test_no_proxy_rotation(self):
        """video 项目明确不用代理池，本项目也不引入——单账号本机发布。"""
        import inspect

        src = inspect.getsource(_base)
        self.assertNotIn("http_proxy", src, "不该引入代理配置")


if __name__ == "__main__":
    unittest.main()
