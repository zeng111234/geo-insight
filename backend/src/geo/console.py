"""控制台编码归一：让所有 CLI 在任意 Windows 代码页下都能打印中文。

为什么需要这个模块
------------------
本项目的输出文案是中文，但 Python 3.12 之前的 Windows 上，`sys.stdout` 的默认
编码取的是系统 ANSI 代码页（`locale.getpreferredencoding()`）：
  - 中文 Windows 是 cp936，打印 GBK 里没有的字符会崩；
  - 英文 Windows 是 cp1252，**任何中文都会崩**（`UnicodeEncodeError:
    'charmap' codec can't encode ...`）。
后者不是理论风险：本项目的回归测试在英文 Windows 上一次性红了 8 条
（6 条发布器包装脚本 + 2 条全链路演练），全部是这一个原因。

修法选择
--------
设 `PYTHONUTF8=1` 或 `PYTHONIOENCODING` 只能治"我们自己启动的子进程"，
治不了用户手敲 `python scripts/doctor.py`，也治不了 `start.bat` 之外的场景。
所以这里在**进程内**把 stdout/stderr 重挂成 UTF-8：入口显式调一次
`use_utf8_console()`，不依赖调用方的环境变量。

为什么不用 `errors="replace"`
------------------------------
替换成 `?` 会让"数字对不上"这类问题变得难查。用 `backslashreplace`
保留可逆信息（`\u8fbd`），日志里仍然能看出原本是哪个字。
"""

from __future__ import annotations

import sys
from typing import IO


def use_utf8_console() -> None:
    """把 stdout/stderr 切到 UTF-8，可重复调用。

    幂等且静默失败：编码已对就跳过；流不支持 `reconfigure`（被替换成
    StringIO 的测试环境、被管道包装的流）就放弃——让调用方继续跑，
    不要因为"修日志"把业务逻辑搞崩。
    """
    for stream in (sys.stdout, sys.stderr):
        _reconfigure(stream)


def _reconfigure(stream: IO[str] | None) -> None:
    if stream is None:
        return
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        current = (getattr(stream, "encoding", "") or "").lower()
        if current.replace("-", "") == "utf8":
            return
        reconfigure(encoding="utf-8", errors="backslashreplace")
    except (ValueError, OSError, LookupError):
        # 流已关闭 / 不支持改编码 / 编码名不被接受——都不是致命错误，
        # 保持原样比中断进程好。
        return