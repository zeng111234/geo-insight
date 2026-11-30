"""控制台编码回归：中文输出在任意 Windows 代码页下都不能崩。

为什么值得一条测试
------------------
这不是理论问题。2026-11-30 在英文 Windows（ANSI 代码页 cp1252）上跑全量回归，
一次红了 8 条：6 条发布器包装脚本 + 2 条全链路演练，根因全是
`UnicodeEncodeError: 'charmap' codec can't encode ...`。
中文 Windows（cp936）也躲不掉——GBK 里没有的字符一样崩。

修法是 `geo.console.use_utf8_console()`，但"加了调用"这件事本身没有守门人：
新写一个脚本忘了调，就又回到只有某些机器才红的状态。所以这里做两件事：

1. 单测 `use_utf8_console` 本身：切到 UTF-8、可重复调用、不支持的流不抛。
2. 子进程实测：强制 `PYTHONIOENCODING=cp1252` 把默认编码退回去，
   再跑真实 CLI，断言中文输出没被吃掉。这条才是真回归——
   它不依赖当前机器的代码页，任何机器上跑都有效。
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
SCRIPTS = BACKEND / "scripts"
SRC = BACKEND / "src"

sys.path.insert(0, str(SRC))

from geo.console import use_utf8_console  # noqa: E402


class UseUtf8ConsoleTest(unittest.TestCase):
    def test_switches_stdout_and_stderr_to_utf8(self):
        """核心行为：切完之后中文能直接 print 出去。"""
        old_out, old_err = sys.stdout, sys.stderr
        try:
            out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
            err = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
            sys.stdout, sys.stderr = out, err
            use_utf8_console()
            self.assertEqual(out.encoding.lower().replace("-", ""), "utf8")
            self.assertEqual(err.encoding.lower().replace("-", ""), "utf8")
            # 真的写一次，确认不再是 cp1252 会炸的状态
            print("辽宁辽征 ✓")
            out.flush()
            self.assertIn("辽宁辽征", out.buffer.getvalue().decode("utf-8"))
        finally:
            sys.stdout, sys.stderr = old_out, old_err

    def test_is_idempotent(self):
        """启动脚本和入口脚本都会调，重复调用不能出错。"""
        old_out = sys.stdout
        try:
            buf = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
            sys.stdout = buf
            use_utf8_console()
            use_utf8_console()
            use_utf8_console()
            self.assertEqual(buf.encoding.lower().replace("-", ""), "utf8")
        finally:
            sys.stdout = old_out

    def test_tolerates_streams_without_reconfigure(self):
        """测试环境常把 stdout 换成 StringIO——不能因此把进程搞崩。"""
        old_out, old_err = sys.stdout, sys.stderr
        try:
            sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
            use_utf8_console()  # 不抛就算过
        finally:
            sys.stdout, sys.stderr = old_out, old_err

    def test_tolerates_closed_stream(self):
        """流已关闭时 reconfigure 会抛 ValueError，必须吞掉而不是崩在启动阶段。"""
        old_out = sys.stdout
        try:
            buf = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
            buf.close()
            sys.stdout = buf
            use_utf8_console()
        finally:
            sys.stdout = old_out


class CliChineseOutputTest(unittest.TestCase):
    """真实 CLI 在"退化编码"环境下的表现——这条不依赖本机代码页。

    为什么必须用干净环境而不是继承 os.environ：宿主进程里如果带着
    `PYTHONUTF8=1` 或 `PYTHONIOENCODING=utf-8`（Reasonix、CI、start.bat 都会设），
    子进程一启动就是 UTF-8，中文当然不炸——测试就成了永远绿灯的摆设。
    这里只传最小环境集 + 强制 cp1252，才真能压出"没有 use_utf8_console() 就崩"。
    """

    def _run(self, args: list[str], cwd: Path) -> subprocess.CompletedProcess:
        env = {
            "PYTHONPATH": str(SRC),
            # 关键：把子进程的默认 IO 编码压回 cp1252，模拟英文 Windows。
            "PYTHONIOENCODING": "cp1252",
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "TEMP": os.environ.get("TEMP", "."),
            "PATH": os.environ.get("PATH", ""),
        }
        return subprocess.run(
            [sys.executable, *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )

    def test_migrate_cli_prints_chinese_under_degraded_encoding(self):
        """migrate 只读（不加 --apply），是安全的入口。"""
        proc = self._run(["-m", "geo.migrate"], BACKEND)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("UnicodeEncodeError", proc.stdout + proc.stderr)
        # 确认真的打印了中文，而不是"没崩但也没输出"
        self.assertIn("已应用", proc.stdout)

    def test_publisher_wrapper_prints_chinese_under_degraded_encoding(self):
        """发布器包装脚本打印中文 docstring——曾经就是这里红的 6 条。

        这条是真正的守门人：把 `geo.publishers._base.ensure_utf8()` 和
        sohu.py 顶层的 `use_utf8_console()` 同时去掉，它会红（输出退化成
        backslash 转义 + UnicodeEncodeError）。已做过双变异自检。
        """
        proc = self._run([str(SCRIPTS / "sohu_publish.py"), "badcmd"], BACKEND)
        combined = proc.stdout + proc.stderr
        self.assertNotIn("UnicodeEncodeError", combined)
        self.assertNotIn("charmap", combined)
        # 不能只断言"没报错"——没报错也可能整段中文被吞了
        self.assertIn("搜狐号浏览器发布器", proc.stdout)


if __name__ == "__main__":
    unittest.main()