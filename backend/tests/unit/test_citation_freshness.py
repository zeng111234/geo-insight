"""信源发布时间分档：以答案采集日为基准，不推测、未知单列。

用户 2026-11-30 反馈：已接入真实采集，页面却提示「真实采集尚未接入、没有发布时间字段」。
查明库里 published_at 已是精确 ISO 时间，旧文案双重过时——这里锁定真分档口径，
防止有人退回「已知/未知」两档或改用今天当基准。
"""

import tempfile
import unittest
from pathlib import Path

from geo.repositories import import_repository as import_repo
from geo.repositories import sqlite_repository as repo
from tests import fixtures


class CitationFreshnessTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = fixtures.build_minimal_db(Path(self._tmp.name) / "t.db")
        self.addCleanup(self.conn.close)
        self.start, self.end = "2026-11-01", "2026-11-30"

    def _cite(self, collected_at: str, published_at: str | None, url: str):
        # text 带 url 才能避开 row_hash 去重（同日同问题的答案 hash 会撞）。
        aid = fixtures.add_answer(self.conn, collected_at, text="answer for " + url)
        import_repo.insert_citation(self.conn, aid, {
            "url": url,
            "url_hash": "hash-" + url,
            "domain": "example.com",
            "media_type": "news",
            "owner_type": "media",
            "position": 1,
            "cite_type": "inline",
            "published_at": published_at,
        })

    def summary(self):
        return repo.citation_summary(
            self.conn, fixtures.TRACKER, self.start, self.end, None, None
        )["freshness"]

    def test_buckets_by_collection_day_not_today(self):
        # 采集日 11-10，信源发布 11-09 → 差 1 天，应算 day。
        # 用今天(11-30)算会是 21 天→month，这就是旧口径的误导之处。
        self._cite("2026-11-10T09:00:00+08:00", "2026-11-09T08:00:00+08:00", "u1")
        f = self.summary()
        self.assertEqual(f["counts"]["day"], 1, "应以采集日为基准算 1 天内")
        self.assertEqual(f["counts"]["month"], 0, "不该用今天当基准")

    def test_all_buckets_and_unknown(self):
        # 采集日固定 11-20，按发布日拉开档位。
        self._cite("2026-11-20T09:00:00+08:00", "2026-11-19T08:00:00+08:00", "u-day")
        self._cite("2026-11-20T09:00:00+08:00", "2026-11-15T08:00:00+08:00", "u-week")
        self._cite("2026-11-20T09:00:00+08:00", "2026-10-25T08:00:00+08:00", "u-month")
        self._cite("2026-11-20T09:00:00+08:00", "2026-09-01T08:00:00+08:00", "u-old")
        self._cite("2026-11-20T09:00:00+08:00", None, "u-unknown")
        counts = self.summary()["counts"]
        self.assertEqual(
            {k: counts[k] for k in ("day", "week", "month", "older", "unknown")},
            {"day": 1, "week": 1, "month": 1, "older": 1, "unknown": 1},
        )
        shares = self.summary()["shares"]
        self.assertAlmostEqual(sum(shares.values()), 1.0, places=3, msg="占比应归一")

    def test_future_published_at_is_unknown_not_day(self):
        # 发布时间晚于采集日=数据异常，按未知处理，绝不算「1 天内」。
        self._cite("2026-11-10T09:00:00+08:00", "2026-11-29T08:00:00+08:00", "u-future")
        f = self.summary()
        self.assertEqual(f["counts"]["unknown"], 1)
        self.assertEqual(f["counts"]["day"], 0)

    def test_no_citations_returns_none_shares(self):
        f = self.summary()
        self.assertEqual(sum(f["counts"].values()), 0)
        self.assertIsNone(f["shares"]["day"], "无数据时占比必须是 None，不能显示 0%")

    def test_unknown_share_matches_legacy_field(self):
        """新分档的 unknown 占比必须等于旧字段，否则两套口径打架。"""
        self._cite("2026-11-20T09:00:00+08:00", None, "u1")
        self._cite("2026-11-20T09:00:00+08:00", "2026-11-19T08:00:00+08:00", "u2")
        summary = repo.citation_summary(self.conn, fixtures.TRACKER, self.start, self.end, None, None)
        self.assertEqual(summary["freshness"]["shares"]["unknown"], summary["unknown_published_share"])


if __name__ == "__main__":
    unittest.main()
