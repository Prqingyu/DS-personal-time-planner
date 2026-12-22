"""调度边界：空任务、全部完成、已截止、超一周时长、非法规则/会议、重复 id。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import Busy, Task, WEEK_SLOTS  # noqa: E402
from src.scheduler import Scheduler  # noqa: E402
from tests.support import plan_invariants  # noqa: E402


class EmptyAndDoneTests(unittest.TestCase):
    def test_empty_task_list(self):
        scheduler = Scheduler([], [], now=248)
        result = scheduler.plan()
        self.assertEqual(result.task_views, [])
        self.assertEqual(result.blocks, [])
        self.assertEqual(result.decisions, [])
        self.assertEqual(result.unscheduled, [])
        self.assertEqual(result.warnings, [])
        self.assertEqual(result.metrics["total_tasks"], 0)
        self.assertEqual(result.metrics["done_tasks"], 0)
        self.assertEqual(result.metrics["scheduled_tasks"], 0)
        self.assertEqual(result.metrics["late_tasks"], 0)
        self.assertEqual(result.metrics["blocked_tasks"], 0)
        self.assertEqual(result.metrics["scheduled_minutes"], 0)
        self.assertEqual(result.metrics["free_minutes"], (WEEK_SLOTS - 248) * 15)
        self.assertEqual(result.metrics["rule_label"], "截止时间优先")
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_all_tasks_already_done(self):
        tasks = [
            Task("a", "A", 2, 40, done=2),
            Task("b", "B", 4, 100, done=9),  # done >= duration 也算完成
            Task("c", "C", 3, 100, done=3, deps=("a",)),
        ]
        scheduler = Scheduler(tasks, [], now=248)
        result = scheduler.plan()
        self.assertEqual([v.status for v in result.task_views], ["done", "done", "done"])
        self.assertTrue(all(v.blocks == [] and v.placed_slots == 0 for v in result.task_views))
        self.assertEqual(result.blocks, [])
        self.assertEqual(result.decisions, [])
        self.assertEqual(result.unscheduled, [])
        self.assertEqual(result.metrics["done_tasks"], 3)
        self.assertEqual(result.metrics["scheduled_tasks"], 0)
        self.assertEqual(result.metrics["late_tasks"], 0)
        self.assertEqual(result.metrics["blocked_tasks"], 0)
        self.assertEqual(result.metrics["scheduled_minutes"], 0)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])
        # 全部已完成的任务不会进入依赖图/就绪堆，因此不会影响时间轴。
        self.assertEqual(result.warnings, [])


class BoundaryTests(unittest.TestCase):
    def test_deadline_already_passed_and_equal_now(self):
        tasks = [
            Task("past", "过去", 2, 247),
            Task("equal", "刚好现在", 2, 248),
            Task("future", "未来", 1, 249),
            Task("blocked_by_past", "下游", 2, 300, deps=("past",)),
        ]
        scheduler = Scheduler(tasks, [], now=248)
        result = scheduler.plan()
        self.assertEqual(result.view_of("past").status, "late")
        self.assertEqual(result.view_of("past").reason, "截止时间已过")
        self.assertEqual(result.view_of("equal").status, "late")
        self.assertEqual(result.view_of("equal").reason, "截止时间已过")
        self.assertEqual(result.view_of("past").blocks, [])
        self.assertEqual(result.view_of("equal").blocks, [])
        self.assertEqual(result.view_of("future").status, "scheduled")
        self.assertEqual(result.view_of("future").blocks, [(248, 249)])
        self.assertEqual(result.view_of("blocked_by_past").status, "blocked")
        self.assertEqual(result.view_of("blocked_by_past").reason, "前置任务无法排入")
        self.assertEqual(result.metrics["late_tasks"], 2)
        self.assertEqual(result.metrics["blocked_tasks"], 1)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_task_duration_longer_than_whole_week(self):
        tasks = [
            Task("c", "连续超长", 700, 672, difficulty=1, continuous=True),
            Task("s", "拆分超长", 700, 672, difficulty=1, continuous=False),
        ]
        scheduler = Scheduler(tasks, [], now=0)
        result = scheduler.plan()
        c_view = result.view_of("c")
        s_view = result.view_of("s")
        self.assertEqual(c_view.status, "late")
        self.assertEqual(c_view.reason, "截止前没有连续 175 小时空档")
        self.assertEqual(c_view.blocks, [])
        self.assertEqual(s_view.status, "late")
        self.assertEqual(s_view.reason, "截止前可用时间不足")
        self.assertEqual(s_view.blocks, [])
        self.assertEqual(result.metrics["scheduled_minutes"], 0)
        self.assertEqual(result.metrics["late_tasks"], 2)
        self.assertEqual(result.metrics["scheduled_tasks"], 0)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_now_after_horizon_does_not_crash_or_place(self):
        tasks = [
            Task("old", "截止早于now", 1, 600),
            Task("late", "周内已无时间", 1, 800, continuous=True),
            Task("split", "周内已无时间2", 1, 800, continuous=False),
        ]
        scheduler = Scheduler(tasks, [], now=700)
        result = scheduler.plan()
        self.assertEqual(result.blocks, [])
        self.assertEqual(result.decisions, [])
        self.assertEqual(result.metrics["free_minutes"], 0)
        self.assertEqual(result.view_of("old").reason, "截止时间已过")
        for task_id in ("late", "split"):
            self.assertEqual(result.view_of(task_id).status, "late")
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_invalid_rule_and_duplicate_ids(self):
        with self.assertRaises(ValueError):
            Scheduler([], [], now=0, rule="bogus")
        scheduler = Scheduler([], [], now=0)
        with self.assertRaises(ValueError):
            scheduler.set_rule("bogus")
        self.assertEqual(scheduler.rule, "deadline")
        scheduler.set_rule("slack")
        self.assertEqual(scheduler.rule, "slack")

        duplicate = Scheduler([Task("x", "X", 1, 10), Task("x", "X2", 2, 20)], [], now=0)
        with self.assertRaises(ValueError):
            duplicate.plan()

    def test_busy_overlap_in_scheduler_input_raises(self):
        busy = [Busy("a", "A", 10, 20, "class"), Busy("b", "B", 15, 25, "rest")]
        scheduler = Scheduler([], busy, now=0)
        with self.assertRaises(ValueError):
            scheduler.plan()


class BusyValidationTests(unittest.TestCase):
    def test_bad_busy_values_do_not_mutate_busy(self):
        scheduler = Scheduler([Task("t", "T", 2, 100)], [], now=0)
        before = list(scheduler.busy)
        for start, end in [(10, 10), (20, 10), (-1, 3), (670, 700), (0, WEEK_SLOTS + 1)]:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    scheduler.add_busy("坏占用", start, end, kind="外出")
                self.assertEqual(scheduler.busy, before)
        for bad_call in (
            ("", "custom", 10, 20),
            ("   ", "custom", 10, 20),
            ("坏占用", "", 10, 20),
            ("坏占用", "   ", 10, 20),
            ("坏占用", None, 10, 20),
            ("坏占用", "custom", "10", 20),
            ("坏占用", "custom", 10, None),
        ):
            title, kind, start, end = bad_call
            with self.subTest(title=title, kind=kind, start=start, end=end):
                with self.assertRaises(ValueError):
                    scheduler.add_busy(title, start, end, kind=kind)  # type: ignore[arg-type]
                self.assertEqual(scheduler.busy, before)

        # 参数校验全过、但既有任务表让后续 plan() 失败时，新 busy 要撤回。
        broken = Scheduler(
            [Task("dup", "A", 1, 50), Task("dup", "B", 1, 50)], [], now=0
        )
        before_broken = list(broken.busy)
        with self.assertRaises(ValueError):
            broken.add_busy("不应留下", 10, 20, kind="外出")
        self.assertEqual(broken.busy, before_broken)
        self.assertIsNone(broken.last_result)

    def test_busy_ids_are_unique_and_result_contains_them(self):
        scheduler = Scheduler([], [], now=0)
        first = scheduler.add_busy("检修", 10, 20, kind="设备检修")
        second = scheduler.add_busy("会二", 30, 40)  # 默认 kind="custom"
        self.assertEqual([b.id for b in scheduler.busy], ["busy-1", "busy-2"])
        self.assertEqual([b.title for b in scheduler.busy], ["检修", "会二"])
        self.assertEqual([b.kind for b in scheduler.busy], ["设备检修", "custom"])
        self.assertEqual(len(second.busy), 2)
        self.assertEqual(len(first.busy), 1)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, second), [])
        # 与已有占用重叠也报错，且不新增。
        with self.assertRaises(ValueError) as ctx:
            scheduler.add_busy("重叠占用", 39, 45, kind="医院预约")
        self.assertIn("占用", str(ctx.exception))
        self.assertEqual(len(scheduler.busy), 2)

    def test_busy_without_tasks_still_builds_valid_timeline(self):
        scheduler = Scheduler([], [], now=0)
        result = scheduler.add_busy("占位", 10, 20, kind="外出")
        self.assertEqual(result.blocks, [])
        self.assertEqual(result.metrics["total_tasks"], 0)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(scheduler.timeline.free_slots(0, 20), 10)
        self.assertEqual(scheduler.timeline.free_slots(20, 672), 652)


if __name__ == "__main__":
    unittest.main()
