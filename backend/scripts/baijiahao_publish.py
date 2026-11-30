# -*- coding: utf-8 -*-
"""百家号发布 CLI:python scripts/baijiahao_publish.py login|check|publish draft.json

子命令转发到 geo.publishers.baijiahao,保持脚本层薄。
2026-11-30 从失效的 API 渠道(baijiahao_check.py,接口已 404)降级为浏览器自动化。
"""
import runpy
import sys
from pathlib import Path

# 从 backend/ 目录直接运行时,geo 包在 src/ 下,不加点会 ModuleNotFoundError
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

if __name__ == "__main__":
    runpy.run_module("geo.publishers.baijiahao", run_name="__main__")
