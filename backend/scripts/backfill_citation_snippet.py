"""从已落盘的原始响应回填 citation.snippet（迁移 024 的一次性数据修复）。

背景：历史采集把 DeepSeek `web_search_tool_result` 里的 snippet 丢了，
迁移 024 加了列但老数据还是 NULL。原始响应都落盘在 backend/data/raw，
按 URL 能把片段找回来——不回填的话，写稿素材仍然只有 URL+标题，空泛依旧。

只回填 snippet IS NULL 的行，不覆盖已有值；归一化 URL 兜底匹配（去 utm / 尾斜杠）；
默认 dry-run，加 --apply 才真正写库。绝不碰 raw 文件，只读。

用法：
    python backend/scripts/backfill_citation_snippet.py            # 预览
    python backend/scripts/backfill_citation_snippet.py --apply    # 真回填
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from geo.collectors.citations import normalize_url
from geo.console import use_utf8_console
from geo.settings import BACKEND_DIR, settings

use_utf8_console()

SNIPPET_LIMIT = 600


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _raw_path(raw_uri: str) -> Path | None:
    if not raw_uri.startswith("collect://raw/"):
        return None
    return BACKEND_DIR / "data" / "raw" / raw_uri[len("collect://raw/"):]


def _snippets_in_raw(path: Path) -> dict[str, str]:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for block in body.get("content") or []:
        if not isinstance(block, dict) or block.get("type") != "web_search_tool_result":
            continue
        for item in block.get("content") or []:
            if not isinstance(item, dict):
                continue
            url, snippet = item.get("url"), item.get("snippet")
            if url and snippet:
                out[str(url)] = " ".join(str(snippet).split())
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="回填 citation.snippet（从本地 raw）")
    ap.add_argument("--apply", action="store_true", help="真写库，默认只预览")
    ap.add_argument("--db", help="指定库路径（默认 settings.database_path），便于在副本上验证")
    args = ap.parse_args(argv)

    import sqlite3

    if args.db:
        conn = sqlite3.connect(args.db)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    else:
        import geo.db as db

        conn = db.connect()
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(citation)")}
        if "snippet" not in cols:
            print("[x] citation 还没有 snippet 列，先启动一次服务让迁移 024 生效")
            return 1

        rows = conn.execute(
            """SELECT c.id, c.url, a.raw_uri
               FROM citation c JOIN answer a ON a.id = c.answer_id
               WHERE c.snippet IS NULL AND a.raw_uri LIKE 'collect://raw/%'"""
        ).fetchall()
        print(f"待回填 citation：{len(rows)} 条")

        # 一个 answer 对应一个 raw 文件，缓存避免重复读盘
        cache: dict[str, dict[str, str]] = {}
        filled = 0
        for row in rows:
            raw_uri = row["raw_uri"]
            if raw_uri not in cache:
                path = _raw_path(raw_uri)
                cache[raw_uri] = _snippets_in_raw(path) if path and path.exists() else {}
            snips = cache[raw_uri]
            if not snips:
                continue
            url = row["url"] or ""
            snippet = snips.get(url) or snips.get(normalize_url(url))
            if snippet is None:
                norm = normalize_url(url)
                snippet = next(
                    (v for k, v in snips.items() if normalize_url(k) == norm), None
                )
            if not snippet:
                continue
            filled += 1
            if args.apply:
                conn.execute(
                    "UPDATE citation SET snippet = ? WHERE id = ?",
                    (_clip(snippet, SNIPPET_LIMIT), row["id"]),
                )

        if args.apply:
            conn.commit()
        print(f"{'已回填' if args.apply else '可回填'}：{filled} 条"
              f"（{len(cache)} 个 raw 文件）")
        if not args.apply and filled:
            print("加 --apply 真正写库")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
