"""时间换算与数据模型测试。"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import (  # noqa: E402
    Busy,
    Decision,
    HeapEntry,
    PlanBlock,
    PlanResult,
    Task,
    TaskView,
    format_clock,
    format_duration,
    format_time,
    minutes_to_slots,
    parse_time,
    slot_to_label,
    slot_to_label_cn,
    slots_to_minutes,
)


class TimeConversionTests(unittest.TestCase):
    def test_parse_time_maps_contract_slots(self):
        cases = {
            "Mon 14:00": 56,
            "Mon 00:00": 0,
            "Mon 12:00": 48,
            "Mon 17:30": 70,
            "Mon 18:00": 72,
            "Tue 08:00": 128,
            "Tue 18:00": 168,
            "Wed 21:00": 276,
            "Thu 12:00": 336,
            "Fri 18:00": 456,
            "Sun 24:00": 672,
            "Mon 24:00": 96,
            "周一 14:00": 56,
            "星期一 14:00": 56,
            "周日 24:00": 672,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_time(text), expected)

    def test_format_helpers_and_labels(self):
        self.assertEqual(format_time(56), "14:00")
        self.assertEqual(format_time(168), "18:00")   # 周二 18:00 → 只显示钟点
        self.assertEqual(format_time(96), "00:00")
        self.assertEqual(format_time(672), "24:00")
        self.assertEqual(format_clock(168), "18:00")
        self.assertEqual(format_clock(96), "00:00")
        self.assertEqual(format_clock(276), "21:00")
        self.assertEqual(slot_to_label(168), "Tue 18:00")
        self.assertEqual(slot_to_label(56), "Mon 14:00")
        self.assertEqual(slot_to_label(672), "Sun 24:00")
        self.assertEqual(slot_to_label_cn(56), "周一 14:00")
        self.assertEqual(slot_to_label_cn(276), "周三 21:00")
        self.assertEqual(slot_to_label_cn(672), "周日 24:00")
        self.assertEqual(format_duration(8), "2 小时")
        self.assertEqual(format_duration(3), "45 分钟")
        self.assertEqual(format_duration(5), "1 小时 15 分钟")

    def test_slot_and_label_roundtrip_for_whole_week(self):
        for slot in range(673):
            with self.subTest(slot=slot):
                self.assertEqual(parse_time(slot_to_label(slot)), slot)
                self.assertEqual(parse_time(slot_to_label_cn(slot)), slot)

    def test_parse_time_rejects_misaligned_or_bad_text(self):
        for text in ("Mon 14:10", "Mon 25:00", "Mon 14:60", "Funday 14:00", "14:00", "Mon", "Mon 14:00 extra"):
            with self.subTest(text=text):
                with self.assertRaises((ValueError, TypeError)):
                    parse_time(text)

    def test_minutes_slots_conversion(self):
        self.assertEqual(minutes_to_slots(120), 8)
        self.assertEqual(minutes_to_slots(30), 2)
        self.assertEqual(minutes_to_slots(15), 1)
        self.assertEqual(minutes_to_slots(0), 0)
        self.assertEqual(slots_to_minutes(8), 120)
        self.assertEqual(slots_to_minutes(3), 45)
        for minutes in (1, 14, 44, 100):
            with self.subTest(minutes=minutes):
                with self.assertRaises(ValueError):
                    minutes_to_slots(minutes)
        with self.assertRaises(ValueError):
            minutes_to_slots(-15)
        with self.assertRaises(ValueError):
            format_time(-1)
        with self.assertRaises(ValueError):
            slot_to_label(673)


class ModelFrameTests(unittest.TestCase):
    def test_task_remaining_done_and_defaults(self):
        task = Task("a", "任务", duration=4, deadline=100)
        self.assertEqual(task.remaining, 4)
        self.assertFalse(task.is_done)
        self.assertEqual(task.difficulty, 1)
        self.assertEqual(task.importance, 3)
        self.assertFalse(task.continuous)
        self.assertEqual(task.deps, ())
        self.assertEqual(task.done, 0)
        self.assertEqual(task.category, "")
        self.assertEqual(task.release, 0)

        partly = Task("b", "部分", 4, 100, done=2)
        self.assertEqual(partly.remaining, 2)
        self.assertFalse(partly.is_done)

        finished = Task("c", "完成", 4, 100, done=4)
        self.assertEqual(finished.remaining, 0)
        self.assertTrue(finished.is_done)

        overdone = Task("d", "超额", 4, 100, done=9)
        self.assertTrue(overdone.is_done)
        self.assertEqual(overdone.remaining, 0)

        listed = Task("e", "列表依赖", 2, 100, deps=["x", "y"])
        self.assertEqual(listed.deps, ("x", "y"))
        self.assertEqual(Task("f", "release", 2, 100, release=8).release, 8)

    def test_task_rejects_invalid_basic_values(self):
        with self.assertRaises(ValueError):
            Task("a", "零时长", 0, 100)
        with self.assertRaises(ValueError):
            Task("a", "负时长", -1, 100)
        with self.assertRaises(ValueError):
            Task("a", "难度", 2, 100, difficulty=4)
        with self.assertRaises(ValueError):
            Task("a", "重要度为 0", 2, 100, importance=0)
        with self.assertRaises(ValueError):
            Task("a", "重要度为 6", 2, 100, importance=6)
        with self.assertRaises(TypeError):
            Task("a", "布尔重要度", 2, 100, importance=True)
        with self.assertRaises(TypeError):
            Task("a", "小数重要度", 2, 100, importance=1.0)
        self.assertEqual(Task("a", "重要度 5", 2, 100, importance=5).importance, 5)
        with self.assertRaises(ValueError):
            Task("a", "负done", 2, 100, done=-1)
        with self.assertRaises(ValueError):
            Task("", "空id", 2, 100)
        with self.assertRaises(ValueError):
            Task("   ", "空白 id", 2, 100)
        with self.assertRaises(ValueError):
            Task("a", "   ", 2, 100)
        with self.assertRaises(TypeError):
            Task("a", "布尔难度", 2, 100, difficulty=True)
        with self.assertRaises(TypeError):
            Task("a", "小数难度", 2, 100, difficulty=1.0)

    def test_busy_validation(self):
        block = Busy("b", "课", 10, 20, "class")
        self.assertEqual(block.length, 10)
        self.assertEqual(block.minutes, 150)
        # kind 不再枚举：任意非空字符串都合法（中英文/新类别均可）；
        # 只有 Timeline 内部段类型 free/task（忽略大小写/首尾空白）保留，不能作占用类别。
        for kind in ("设备检修", "outage", "医院预约", "sleep", "任意分类"):
            with self.subTest(kind=kind):
                block = Busy("b", "x", 10, 20, kind)
                self.assertEqual(block.kind, kind)
        for bad_kind in (
            "", "   ", "\t\n", None, 123, ["class"],
            "free", "task", "FREE", "Task", " free ", "  task\t",
        ):
            with self.subTest(bad_kind=bad_kind):
                with self.assertRaises(ValueError) as ctx:
                    Busy("b", "x", 10, 20, bad_kind)  # type: ignore[arg-type]
                if isinstance(bad_kind, str) and bad_kind.strip().casefold() in ("free", "task"):
                    self.assertIn("保留给时间轴内部，不能作为占用类别", str(ctx.exception))
        with self.assertRaises(ValueError):
            Busy("b", "x", 20, 20, "class")
        with self.assertRaises(ValueError):
            Busy("b", "x", 21, 20, "class")
        with self.assertRaises(ValueError):
            Busy("  ", "空白 id", 10, 20, "class")
        with self.assertRaises(ValueError):
            Busy("b", "  ", 10, 20, "class")
        with self.assertRaises(TypeError):
            Busy("b", "x", True, 20, "class")
        with self.assertRaises(TypeError):
            Busy("b", "x", 10, False, "class")

    def test_dataclasses_expose_all_contract_fields(self):
        expected = {
            Task: {"id", "title", "duration", "deadline", "difficulty", "importance", "continuous", "deps", "done", "category"},
            Busy: {"id", "title", "start", "end", "kind"},
            PlanBlock: {"task_id", "title", "start", "end", "color_key"},
            TaskView: {"task", "status", "placed_slots", "reason", "blocks"},
            HeapEntry: {"task_id", "title", "key", "slack", "deadline", "difficulty", "importance"},
            Decision: {"at", "rule", "chosen_task_id", "chosen_title", "gap", "placed", "heap_before", "candidates", "note"},
            PlanResult: {"rule", "now", "blocks", "task_views", "decisions", "unscheduled", "metrics", "warnings", "busy"},
        }
        for cls, required in expected.items():
            actual = {f.name for f in dataclasses.fields(cls)}
            with self.subTest(cls=cls.__name__):
                self.assertTrue(required <= actual, f"{cls.__name__} 缺字段：{required - actual}")

    def test_view_and_entry_convenience_properties(self):
        task = Task("a", "任务", 8, 100, done=2)
        view = TaskView(task=task, status="scheduled", placed_slots=6, blocks=[(10, 16)])
        self.assertEqual(view.placed_minutes, 90)
        self.assertEqual(view.completed_slots, 8)
        entry = HeapEntry("a", "任务", (4, 112, -1, "a"), 4, 112, 1)
        self.assertEqual(entry.slack_minutes, 60)
        self.assertEqual(entry.deadline_label, "Tue 04:00")
        self.assertEqual(entry.deadline_clock, "04:00")
        self.assertEqual(entry.deadline_label_cn, "周二 04:00")
        block = PlanBlock("a", "任务", 10, 16, "a")
        self.assertEqual(block.minutes, 90)


if __name__ == "__main__":
    unittest.main()
