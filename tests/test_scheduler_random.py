"""随机不变量：200 组随机任务 + 随机忙块，逐组检查全部硬约束。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.scheduler import Scheduler  # noqa: E402
from tests.support import make_random_scenario, plan_invariants  # noqa: E402


class RandomInvariantTests(unittest.TestCase):
    def test_random_invariants_200_groups(self):
        groups = 200
        seeds = [20261215 + i * 97 for i in range(groups)]
        stats = {"scheduled": 0, "done": 0, "late": 0, "blocked": 0, "partial": 0, "decisions": 0}
        for index, seed in enumerate(seeds):
            tasks, busy, now, rule = make_random_scenario(seed)
            scheduler = Scheduler(tasks, busy, now=now, rule=rule)
            before_done = [t.done for t in tasks]
            result = scheduler.plan()
            with self.subTest(group=index, seed=seed):
                issues = plan_invariants(scheduler, result)
                self.assertEqual(issues, [], f"seed={seed} 不变量违例：{issues}")
                self.assertEqual(scheduler.timeline.validate(), [], f"seed={seed}")
                self.assertEqual([t.done for t in tasks], before_done, "plan 不应修改 task.done")
                for view in result.task_views:
                    stats[view.status] = stats.get(view.status, 0) + 1
                stats["decisions"] += len(result.decisions)

                # 每 25 组顺带验证 plan() 纯重算：再跑一次，结果一模一样。
                if index % 25 == 0:
                    again = scheduler.plan()
                    self.assertEqual(again.blocks, result.blocks, f"seed={seed}: 重复 plan 块变了")
                    self.assertEqual(again.metrics, result.metrics, f"seed={seed}: 重复 plan 指标变了")
                    self.assertEqual(plan_invariants(scheduler, again), [])

        self.assertEqual(len(seeds), 200)
        # 随机集确实覆盖了多种结局，而不是全部空跑。
        self.assertGreater(stats["scheduled"], 0)
        self.assertGreater(stats["late"], 0)
        self.assertGreater(stats["blocked"], 0)
        self.assertGreater(stats["done"], 0)


if __name__ == "__main__":
    unittest.main()
