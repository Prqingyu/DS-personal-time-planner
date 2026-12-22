"""通用性测试：占用 kind 不再是枚举；add_busy 对任意非空 kind 一视同仁。"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import Busy, Task  # noqa: E402
from src.scheduler import Scheduler  # noqa: E402
from src.timeline import Timeline  # noqa: E402
from tests.support import KIND_CHOICES, make_random_busy, plan_invariants  # noqa: E402


class GenericBusyKindTests(unittest.TestCase):
    def test_busy_accepts_any_nonempty_kind_and_timeline_keeps_it(self):
        kinds = ["设备检修", "外出", "医院预约", "停电", "outage", "power cut", "未知类别 XYZ"]
        for kind in kinds:
            with self.subTest(kind=kind):
                block = Busy("b", "任意占用", 10, 20, kind)
                self.assertEqual(block.kind, kind)
                timeline = Timeline([block], 100)
                self.assertEqual(timeline.node_at(10).kind, kind)
                self.assertEqual(timeline.node_at(19).kind, kind)
                self.assertEqual(timeline.node_at(10).ref, "b")
                self.assertEqual(timeline.free_segments(0, 100), [(0, 10), (20, 100)])
                self.assertEqual(timeline.free_slots(0, 100), 90)
                self.assertEqual(timeline.validate(), [])
        for bad in (
            "", "   ", "\t\n", None, 123, ["out"], {"kind": "x"},
            "free", "task", "FREE", "Task", " free ", "  task\t",
        ):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(ValueError) as ctx:
                    Busy("b", "x", 10, 20, bad)  # type: ignore[arg-type]
                if isinstance(bad, str) and bad.strip().casefold() in ("free", "task"):
                    self.assertIn("保留给时间轴内部，不能作为占用类别", str(ctx.exception))

    def test_add_busy_chinese_and_unknown_kinds_replan_and_avoid_them(self):
        scheduler = Scheduler(
            [Task("study", "学习", 12, 60, continuous=False)], [], now=0
        )
        base = scheduler.plan()
        self.assertEqual(base.view_of("study").status, "scheduled")
        self.assertEqual(sum(b - a for a, b in base.view_of("study").blocks), 12)

        specs = [("外出", 4, 8, "外出"), ("设备检修", 12, 16, "设备检修"), ("医院预约", 20, 24, "医院预约")]
        busy_records = []
        for index, (title, start, end, kind) in enumerate(specs, start=1):
            result = scheduler.add_busy(title, start, end, kind=kind)
            busy_records.append((start, end, kind))
            added = scheduler.busy[-1]
            self.assertEqual((added.id, added.title, added.start, added.end, added.kind),
                             (f"busy-{index}", title, start, end, kind))
            self.assertEqual(added.kind, kind)          # 原样保留，不归一化
            self.assertEqual(len(scheduler.busy), index)
            self.assertEqual(result.rule, "deadline")
            self.assertEqual(len([b for b in result.busy if b.kind == kind]), 1)
            self.assertEqual(scheduler.timeline.node_at(start).kind, kind)
            self.assertEqual(scheduler.timeline.node_at(end - 1).kind, kind)
            self.assertEqual(scheduler.timeline.validate(), [])
            view = result.view_of("study")
            self.assertEqual(view.status, "scheduled")
            self.assertEqual(view.placed_slots, 12)
            for block in result.blocks:
                self.assertFalse(
                    block.start < end and start < block.end,
                    f"任务块 {block} 占用了 {kind} [{start}, {end})",
                )
            for a, b, _ in busy_records:
                for block in result.blocks:
                    self.assertFalse(block.start < b and a < block.end)
            self.assertEqual(plan_invariants(scheduler, result), [])

        self.assertTrue(all(b.kind != "meeting" for b in scheduler.busy))
        self.assertEqual([b.kind for b in scheduler.busy], ["外出", "设备检修", "医院预约"])
        self.assertEqual([b.id for b in scheduler.busy], ["busy-1", "busy-2", "busy-3"])

    def test_add_busy_default_kind_id_and_meeting_wrapper(self):
        scheduler = Scheduler([], [], now=0)
        result = scheduler.add_busy("临时检修", 10, 20)
        self.assertEqual(result.busy[-1].kind, "custom")
        self.assertEqual(result.busy[-1].id, "busy-1")
        scheduler.add_busy("停电", 30, 40, kind="停电")
        self.assertEqual([b.id for b in scheduler.busy], ["busy-1", "busy-2"])
        self.assertEqual([b.kind for b in scheduler.busy], ["custom", "停电"])

        # add_meeting 保留为兼容薄包装：kind 固定为 "meeting"，id 同样 busy-<n>。
        legacy = Scheduler([], [], now=0)
        legacy_result = legacy.add_meeting("旧式会议", 10, 20)
        self.assertEqual(legacy.busy[-1].kind, "meeting")
        self.assertEqual(legacy.busy[-1].id, "busy-1")
        self.assertEqual(legacy.busy[-1].title, "旧式会议")
        self.assertEqual((legacy.busy[-1].start, legacy.busy[-1].end), (10, 20))
        explicit = Scheduler([], [], now=0).add_busy("旧式会议", 10, 20, kind="meeting")
        self.assertEqual(legacy_result.busy, explicit.busy)
        self.assertEqual(legacy_result.blocks, explicit.blocks)
        self.assertEqual(legacy_result.metrics, explicit.metrics)

    def test_add_busy_id_skips_existing_busy_suffixes(self):
        busy = [
            Busy("busy-1", "已有占用1", 0, 2, "外出"),
            Busy("busy-3", "已有占用3", 5, 6, "设备检修"),
        ]
        scheduler = Scheduler([], busy, now=0)
        scheduler.add_busy("新占用", 10, 20, kind="医院预约")
        self.assertEqual(scheduler.busy[-1].id, "busy-2")
        scheduler.add_busy("再一个", 30, 40, kind="停电")
        self.assertEqual(scheduler.busy[-1].id, "busy-4")
        self.assertEqual(len({b.id for b in scheduler.busy}), 4)

    def test_busy_conflict_message_says_occupancy_not_meeting(self):
        # 没有插入任何 meeting，只和课表冲突，报错仍要是通用的“占用”。
        scheduler = Scheduler(
            [Task("t", "T", 2, 100)], [Busy("c", "遥感原理", 32, 39, "class")], now=0
        )
        scheduler.plan()
        before = list(scheduler.busy)
        with self.assertRaises(ValueError) as ctx:
            scheduler.add_busy("冲突体检", 32, 35, kind="医院预约")
        message = str(ctx.exception)
        self.assertIn("占用", message)
        self.assertIn("重叠", message)
        self.assertNotIn("会议", message)
        self.assertEqual(scheduler.busy, before)

        # 两个非 meeting 的占用互不自知地冲突，文案同样是“占用”。
        scheduler.add_busy("外出", 64, 68, kind="外出")
        with self.assertRaises(ValueError) as ctx:
            scheduler.add_busy("检修", 66, 70, kind="设备检修")
        message = str(ctx.exception)
        self.assertIn("占用", message)
        self.assertIn("重叠", message)
        self.assertNotIn("会议", message)
        self.assertEqual([b.kind for b in scheduler.busy], ["class", "外出"])

    def test_add_busy_invalid_arguments_never_mutate(self):
        scheduler = Scheduler([], [], now=0)
        before = list(scheduler.busy)
        bad_calls = [
            ("", 10, 20, "custom"),
            ("   ", 10, 20, "custom"),
            ("x", 10, 20, ""),
            ("x", 10, 20, "   "),
            ("x", 10, 20, None),
            ("x", 10, 20, 123),
            ("x", 10, 20, "free"),
            ("x", 10, 20, "task"),
            ("x", 10, 20, "FREE"),
            ("x", 10, 20, "  Task "),
            ("x", True, 20, "custom"),
            ("x", 10, False, "custom"),
            ("x", 10, 10, "custom"),
            ("x", 20, 10, "custom"),
            ("x", -1, 3, "custom"),
            ("x", 0, 673, "custom"),
        ]
        for title, start, end, kind in bad_calls:
            with self.subTest(title=title, start=start, end=end, kind=kind):
                with self.assertRaises(ValueError) as ctx:
                    scheduler.add_busy(title, start, end, kind=kind)  # type: ignore[arg-type]
                if isinstance(kind, str) and kind.strip().casefold() in ("free", "task"):
                    self.assertIn("保留给时间轴内部，不能作为占用类别", str(ctx.exception))
                self.assertEqual(scheduler.busy, before)

    def test_random_busy_kinds_include_non_enum_values(self):
        self.assertTrue(any(kind not in {"class", "meeting", "rest", "completed", "custom"} for kind in KIND_CHOICES))
        self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for kind in KIND_CHOICES for ch in kind))
        rng = random.Random(20261216)
        blocks = make_random_busy(rng, n_blocks=12)
        self.assertTrue(blocks)
        kinds = {block.kind for block in blocks}
        self.assertTrue(any(kind not in {"class", "meeting", "rest", "completed", "custom"} for kind in kinds))
        for block in blocks:
            self.assertTrue(isinstance(block.kind, str) and block.kind.strip())


if __name__ == "__main__":
    unittest.main()
