"""演示库不生成假发布记录契约。

用户反馈任务发布页「很多失败日志和假数据，起不到作用」——seed 生成的 6 条假
publication（demo-article 假回链 + 模拟失败日志）让页面像真发布事故现场。
修复：run.py 启动/--reset 重建演示库时传 include_demo_publications=False；
seed() 默认仍 True，保留集成测试（test_content 等）的效果对比夹具。

本契约守住这个接线：以后有人把 run.py 改回裸 seed()，--reset 就会把假数据
带回发布页，这里会红。
"""
import unittest

from geo.settings import PROJECT_ROOT

RUN = (PROJECT_ROOT / "backend" / "run.py").read_text(encoding="utf-8")
SEED = (PROJECT_ROOT / "backend" / "src" / "geo" / "seed.py").read_text(encoding="utf-8")


class SeedNoDemoPublicationTest(unittest.TestCase):
    def test_run_passes_flag_on_both_seed_calls(self):
        """run.py 的 --reset 与首次启动两处 seed() 都必须显式关掉假 publication。"""
        self.assertEqual(RUN.count("seed(include_demo_publications=False)"), 2,
                         "run.py 应有两处 seed(False)：--reset 与首次启动")
        self.assertNotIn("\n        seed()\n", RUN, "还有裸 seed() 调用会把假数据带回演示库")

    def test_seed_signature_and_passthrough(self):
        """seed() 有开关参数且透传给 seed_studio；seed_studio 签名也带该参数。"""
        self.assertIn("def seed(include_demo_publications: bool = True)", SEED)
        self.assertIn("def seed_studio(conn, include_demo_publications: bool = True)", SEED)
        self.assertIn("seed_studio(conn, include_demo_publications=include_demo_publications)", SEED)

    def test_publication_inserts_guarded(self):
        """两处假 publication 插入都在 if include_demo_publications 块内。"""
        # 两处插入的特征串
        for marker in ("demo-article-1", "demo-article-2", "demo-article-3", "ART_PUBFAIL"):
            self.assertIn(marker, SEED)
        # 至少有 2 处条件守卫包住插入（2 条 published + list 循环）
        self.assertGreaterEqual(SEED.count("if include_demo_publications:"), 2,
                                "假 publication 插入没有全部被条件守卫")

    def test_default_still_true_for_tests(self):
        """默认 True 不能改——集成测试靠 seed() 的假 publication 做效果对比夹具。"""
        self.assertIn("include_demo_publications: bool = True", SEED)


if __name__ == "__main__":
    unittest.main()
