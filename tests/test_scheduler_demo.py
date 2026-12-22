"""演示场景：两种规则 × 有无临时会议（QYN 真实课表版，now=周三 14:00）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.demo_data import DATA_PATH, load_data, make_scheduler  # noqa: E402
from src.models import format_clock, format_time, parse_time  # noqa: E402
from tests.support import plan_invariants  # noqa: E402

MEETING = (256, 260)  # 周三 16:00–17:00（now 所在日 192 + 16:00 的 64 槽）

# 所有任务（除 clean 已完成）的块。键 = (rule, 是否插入会议)
EXPECTED_BLOCKS = {
    ("deadline", False): {
        "clean": [],
        "english": [(248, 250)],
        "report": [(250, 258)],
        "chart": [(258, 261)],
        "review": [(261, 265)],
        "layout": [(265, 268)],
        "group": [(268, 270)],
    },
    ("deadline", True): {
        "clean": [],
        "english": [(248, 250)],
        "report": [],
        "chart": [(250, 253)],
        "review": [(253, 256), (260, 261)],
        "layout": [(261, 264)],
        "group": [],
    },
    ("slack", False): {
        "clean": [],
        "report": [(248, 256)],
        "english": [(256, 258)],
        "chart": [(258, 261)],
        "review": [(261, 265)],
        "layout": [(265, 268)],
        "group": [(268, 270)],
    },
    ("slack", True): {
        "clean": [],
        "report": [(248, 256)],
        "english": [(260, 262)],
        "chart": [(262, 265)],
        "review": [(265, 269)],
        "layout": [(269, 272)],
        "group": [(272, 274)],
    },
}


def build(rule: str, with_meeting: bool):
    scheduler = make_scheduler(rule=rule)
    result = scheduler.plan()
    if with_meeting:
        result = scheduler.add_busy("临时会议", *MEETING, kind="meeting")
    return scheduler, result


class ScenarioBlockTests(unittest.TestCase):
    def test_edf_without_meeting_all_on_time(self):
        scheduler, result = build("deadline", False)
        self.assertEqual(result.rule, "deadline")
        self.assertEqual(result.now, 248)
        self.assertEqual(result.now, parse_time("Wed 14:00"))
        self.assertEqual(result.unscheduled, [])
        for task_id, expected in EXPECTED_BLOCKS[("deadline", False)].items():
            with self.subTest(task=task_id):
                view = result.view_of(task_id)
                self.assertEqual(view.blocks, expected)
        self.assertEqual(result.metrics["total_tasks"], 7)
        self.assertEqual(result.metrics["done_tasks"], 1)
        self.assertEqual(result.metrics["scheduled_tasks"], 6)
        self.assertEqual(result.metrics["late_tasks"], 0)
        self.assertEqual(result.metrics["blocked_tasks"], 0)
        self.assertEqual(result.metrics["scheduled_minutes"], 330)
        self.assertEqual(result.metrics["free_minutes"], 3525)
        self.assertEqual(result.metrics["rule_label"], "截止时间优先")
        self.assertEqual(scheduler.timeline.validate(), [])

    def test_edf_with_meeting_report_late_and_group_blocked(self):
        scheduler, result = build("deadline", True)
        self.assertEqual([v.task.id for v in result.unscheduled], ["report", "group"])
        report = result.view_of("report")
        group = result.view_of("group")
        self.assertEqual(report.status, "late")
        self.assertEqual(report.blocks, [])
        self.assertEqual(report.reason, "截止前没有连续 2 小时空档")
        self.assertEqual(group.status, "blocked")
        self.assertEqual(group.blocks, [])
        self.assertEqual(group.reason, "前置任务无法排入")
        for task_id, expected in EXPECTED_BLOCKS[("deadline", True)].items():
            with self.subTest(task=task_id):
                self.assertEqual(result.view_of(task_id).blocks, expected)

        self.assertEqual(result.metrics["total_tasks"], 7)
        self.assertEqual(result.metrics["done_tasks"], 1)
        self.assertEqual(result.metrics["scheduled_tasks"], 4)
        self.assertEqual(result.metrics["late_tasks"], 1)
        self.assertEqual(result.metrics["blocked_tasks"], 1)
        self.assertEqual(result.metrics["scheduled_minutes"], 180)
        self.assertEqual(result.metrics["free_minutes"], 3615)
        self.assertEqual(scheduler.timeline.validate(), [])

        meeting = [b for b in result.busy if b.kind == "meeting"]
        self.assertEqual(len(meeting), 1)
        self.assertEqual((meeting[0].title, meeting[0].start, meeting[0].end), ("临时会议", 256, 260))
        self.assertEqual(len(result.busy), 30)
        self.assertEqual(len(scheduler.busy), 30)

    def test_slack_without_meeting_all_on_time(self):
        scheduler, result = build("slack", False)
        self.assertEqual(result.unscheduled, [])
        self.assertEqual(result.metrics["scheduled_tasks"], 6)
        self.assertEqual(result.metrics["late_tasks"], 0)
        self.assertEqual(result.metrics["blocked_tasks"], 0)
        self.assertEqual(result.metrics["rule_label"], "时间裕量优先")
        self.assertEqual(result.metrics["free_minutes"], 3525)
        for task_id, expected in EXPECTED_BLOCKS[("slack", False)].items():
            with self.subTest(task=task_id):
                self.assertEqual(result.view_of(task_id).blocks, expected)
        self.assertEqual(scheduler.timeline.validate(), [])

    def test_slack_with_meeting_six_unfinished_all_scheduled(self):
        scheduler, result = build("slack", True)
        unfinished = ["report", "english", "chart", "review", "layout", "group"]
        for task_id in unfinished:
            with self.subTest(task=task_id):
                self.assertEqual(result.view_of(task_id).status, "scheduled")
        self.assertEqual(result.unscheduled, [])
        self.assertEqual(result.metrics["scheduled_tasks"], 6)
        self.assertEqual(result.metrics["done_tasks"], 1)
        self.assertEqual(result.metrics["late_tasks"], 0)
        self.assertEqual(result.metrics["blocked_tasks"], 0)
        self.assertEqual(result.metrics["scheduled_minutes"], 330)

        # 题述关键位置：报告周三 14:00–16:00（8 槽），英语 17:00–17:30（2 槽）。
        report = result.view_of("report")
        english = result.view_of("english")
        self.assertEqual(report.blocks, [(248, 256)])
        self.assertEqual(english.blocks, [(260, 262)])
        self.assertEqual(format_clock(248), "14:00")
        self.assertEqual(format_clock(256), "16:00")
        self.assertEqual(format_clock(260), "17:00")
        self.assertEqual(format_clock(262), "17:30")
        self.assertEqual(format_time(248), "14:00")
        self.assertEqual(format_time(256), "16:00")

        for task_id, expected in EXPECTED_BLOCKS[("slack", True)].items():
            with self.subTest(task=task_id):
                self.assertEqual(result.view_of(task_id).blocks, expected)
        # 每个块都避开 16:00–17:00 会议。
        for block in result.blocks:
            self.assertFalse(block.start < 260 and 256 < block.end, block)
        self.assertEqual(result.metrics["free_minutes"], 3465)
        self.assertEqual(scheduler.timeline.validate(), [])

    def test_all_four_plans_obey_invariants(self):
        for rule in ("deadline", "slack"):
            for with_meeting in (False, True):
                with self.subTest(rule=rule, meeting=with_meeting):
                    scheduler, result = build(rule, with_meeting)
                    self.assertEqual(plan_invariants(scheduler, result), [])
                    self.assertIs(scheduler.last_result, result)
                    self.assertEqual(scheduler.timeline.validate(), [])

    def test_report_continuous_never_splits(self):
        for rule in ("deadline", "slack"):
            for with_meeting in (False, True):
                with self.subTest(rule=rule, meeting=with_meeting):
                    _, result = build(rule, with_meeting)
                    report = result.view_of("report")
                    if report.status == "scheduled":
                        self.assertEqual(len(report.blocks), 1)
                        start, end = report.blocks[0]
                        self.assertEqual(end - start, 8)  # 120 分钟
                        self.assertEqual(report.placed_slots, 8)
                        self.assertLessEqual(end, report.task.deadline)
                    else:
                        # EDF+会议：只能整块排，14:30–16:00 与 17:00–18:00 都不足 2 小时。
                        self.assertEqual(report.status, "late")
                        self.assertEqual(report.blocks, [])
                        self.assertEqual(report.reason, "截止前没有连续 2 小时空档")


class ScenarioDecisionTests(unittest.TestCase):
    # 前两个决策的候选(name, slack槽)；chosen、at、placed 见下面的表。
    FIRST_TWO = {
        ("deadline", False): [
            ("english", 248, (248, 250), ["english", "report", "chart", "review"], [12, 8, 64, 75]),
            ("report", 250, (250, 258), ["report", "chart", "review"], [6, 62, 73]),
        ],
        ("deadline", True): [
            ("english", 248, (248, 250), ["english", "report", "chart", "review"], [8, 4, 60, 71]),
            ("chart", 250, (250, 253), ["report", "chart", "review"], [2, 58, 69]),
        ],
        ("slack", False): [
            ("report", 248, (248, 256), ["report", "english", "chart", "review"], [8, 12, 64, 75]),
            ("english", 256, (256, 258), ["english", "chart", "review", "group"], [4, 56, 67, 99]),
        ],
        ("slack", True): [
            ("report", 248, (248, 256), ["report", "english", "chart", "review"], [4, 8, 60, 71]),
            ("english", 260, (260, 262), ["english", "chart", "review", "group"], [0, 52, 63, 95]),
        ],
    }

    def test_first_two_decisions_candidates_and_chosen(self):
        for (rule, with_meeting), expected_list in self.FIRST_TWO.items():
            scheduler, result = build(rule, with_meeting)
            self.assertGreaterEqual(len(result.decisions), 2)
            for index, (chosen, at, placed, candidate_ids, candidate_slacks) in enumerate(expected_list):
                with self.subTest(rule=rule, meeting=with_meeting, decision=index):
                    decision = result.decisions[index]
                    self.assertEqual(decision.rule, rule)
                    self.assertEqual(decision.chosen_task_id, chosen)
                    self.assertEqual(decision.at, at)
                    self.assertEqual(decision.placed, placed)
                    self.assertEqual([e.task_id for e in decision.candidates], candidate_ids)
                    self.assertEqual([e.slack for e in decision.candidates], candidate_slacks)
                    self.assertEqual(
                        [e.slack for e in decision.heap_before if e.task_id == chosen][0],
                        decision.candidates[[e.task_id for e in decision.candidates].index(chosen)].slack,
                    )
                    self.assertTrue(decision.note.startswith("按裕量排序" if rule == "slack" else "按截止时间排序"))

    def test_slack_meeting_first_decision_numbers_60_vs_120_minutes(self):
        _, result = build("slack", True)
        decision = result.decisions[0]
        self.assertEqual(decision.chosen_task_id, "report")
        self.assertEqual(decision.at, 248)
        self.assertEqual(decision.gap, (248, 256))
        self.assertEqual(decision.placed, (248, 256))
        report = next(e for e in decision.candidates if e.task_id == "report")
        english = next(e for e in decision.candidates if e.task_id == "english")
        self.assertEqual((report.slack, report.slack_minutes, report.deadline), (4, 60, 264))
        self.assertEqual((english.slack, english.slack_minutes, english.deadline), (8, 120, 262))
        self.assertEqual((report.importance, english.importance), (5, 2))
        self.assertEqual(report.key, (4, 264, -5, -3, "report"))
        self.assertLess(report.key, english.key)
        self.assertEqual(english.difficulty, 1)
        self.assertEqual(report.difficulty, 3)
        self.assertIn("按裕量排序", decision.note)
        self.assertIn("60 分", decision.note)
        self.assertIn("120 分", decision.note)
        self.assertEqual(decision.skipped, [])

    def test_edf_meeting_second_decision_skips_report_and_marks_it_late(self):
        _, result = build("deadline", True)
        decision = result.decisions[1]
        self.assertEqual(decision.at, 250)
        self.assertEqual(decision.chosen_task_id, "chart")
        self.assertEqual(decision.placed, (250, 253))
        self.assertEqual(decision.gap, (248, 256))
        self.assertEqual([e.task_id for e in decision.candidates], ["report", "chart", "review"])
        self.assertEqual(decision.candidates[0].slack, 2)  # 30 分钟
        self.assertEqual(decision.skipped, [("report", "截止前没有连续 2 小时空档")])
        self.assertIn("遥感报告", decision.note)
        self.assertIn("未排入", decision.note)
        self.assertIn("截止前没有连续 2 小时空档", decision.note)
        report = result.view_of("report")
        self.assertEqual(report.status, "late")
        self.assertEqual(report.reason, "截止前没有连续 2 小时空档")

    def test_notes_are_readable_and_never_show_hours_over_24(self):
        # 新演示日现在是周三；note 仍只能用中文星期+钟点，不能出现 42:00/69:00/旧英文 Mon。
        for rule in ("deadline", "slack"):
            for with_meeting in (False, True):
                _, result = build(rule, with_meeting)
                if rule == "deadline":
                    self.assertIn("周三", result.decisions[0].note)
                for decision in result.decisions:
                    with self.subTest(rule=rule, meeting=with_meeting, at=decision.at):
                        self.assertNotIn("42:00", decision.note)
                        self.assertNotIn("69:00", decision.note)
                        self.assertNotIn("Mon ", decision.note)
                        self.assertNotIn("周一", decision.note)
                        self.assertTrue(
                            "先排" in decision.note or "排入" in decision.note,
                            decision.note,
                        )


class DemoDataTests(unittest.TestCase):
    def test_json_file_and_units(self):
        raw = load_data()
        self.assertTrue(DATA_PATH.is_file())
        self.assertEqual(DATA_PATH.name, "demo_week.json")
        self.assertEqual(raw["now"], "Wed 14:00")
        self.assertEqual(len(raw["tasks"]), 7)
        self.assertEqual(len(raw["busy"]), 29)
        self.assertEqual(len({b["id"] for b in raw["busy"]}), 29)
        self.assertEqual(raw["timetable_source"]["week"], "2026-12-21 至 2026-12-27")
        by_id = {t["id"]: t for t in raw["tasks"]}
        self.assertEqual(by_id["report"]["duration"], 120)  # JSON 的 duration 是分钟
        self.assertEqual(by_id["english"]["duration"], 30)
        self.assertEqual(by_id["clean"]["done"], 15)
        self.assertEqual(by_id["report"]["deadline"], "Wed 18:00")
        self.assertEqual(by_id["clean"]["deps"], [])
        self.assertEqual(by_id["group"]["deps"], ["report"])
        self.assertEqual(len({t["id"] for t in raw["tasks"]}), 7)

    def test_make_scheduler_returns_fresh_objects_with_slot_units(self):
        s1 = make_scheduler()
        s2 = make_scheduler()
        self.assertIsNot(s1, s2)
        self.assertIsNot(s1.tasks, s2.tasks)
        self.assertIsNot(s1.tasks[0], s2.tasks[0])
        self.assertIsNot(s1.busy, s2.busy)
        self.assertEqual(s1.now, 248)
        self.assertEqual(s1.rule, "deadline")
        self.assertEqual(s1.now, 248)
        by_id = {t.id: t for t in s1.tasks}
        self.assertEqual([t.id for t in s1.tasks], ["clean", "report", "english", "chart", "review", "layout", "group"])
        self.assertEqual((by_id["clean"].duration, by_id["clean"].done, by_id["clean"].is_done), (1, 1, True))
        self.assertEqual((by_id["report"].duration, by_id["report"].deadline, by_id["report"].difficulty), (8, 264, 3))
        self.assertTrue(by_id["report"].continuous)
        self.assertEqual((by_id["english"].duration, by_id["english"].deadline), (2, 262))
        self.assertEqual((by_id["chart"].duration, by_id["chart"].deadline, by_id["chart"].continuous), (3, 360, False))
        self.assertEqual((by_id["review"].duration, by_id["review"].deadline), (4, 372))
        self.assertEqual((by_id["layout"].duration, by_id["layout"].deadline, by_id["layout"].deps), (3, 432, ("review",)))
        self.assertEqual((by_id["group"].duration, by_id["group"].deadline, by_id["group"].deps), (2, 456, ("report",)))
        self.assertEqual(by_id["report"].deps, ("clean",))
        self.assertEqual(by_id["chart"].deps, ("clean",))

        self.assertEqual(s1.busy[0].kind, "rest")
        self.assertEqual(len(s1.busy), 29)
        # 2026-12-21..25 的 12 节课（QYN 原始时段按 15 分钟槽向下/向上取整）。
        kinds = {(b.title, b.start, b.end, b.kind) for b in s1.busy}
        self.assertEqual(
            {(b.id, b.title, b.start, b.end) for b in s1.busy if b.kind == "class"},
            {
                ("qyn-2026-12-21-1-2", "地理信息系统原理 · B501", 32, 39),
                ("qyn-2026-12-21-3-4", "概率统计（理工类） · C305", 40, 48),
                ("qyn-2026-12-21-7-8", "数字地形测量学 · B501", 66, 73),
                ("qyn-2026-12-22-3-4", "英语学术交流 · E204", 136, 144),
                ("qyn-2026-12-22-5-6", "数据结构与算法 · A303", 153, 160),
                ("qyn-2026-12-22-7-8", "遥感原理与方法 · B210", 162, 169),
                ("qyn-2026-12-23-1-2", "大学物理（工）下 · D404", 224, 231),
                ("qyn-2026-12-23-3-4", "体育 · 校内(户外)", 232, 240),
                ("qyn-2026-12-24-2-4", "毛泽东思想和中国特色社会主义理论体系概论 · F405", 323, 336),
                ("qyn-2026-12-25-1-2", "地理信息系统原理 · B501", 416, 423),
                ("qyn-2026-12-25-3-4", "大学物理（工）下 · D404", 424, 432),
                ("qyn-2026-12-25-5-6", "人工智能导论（理工） · E202", 441, 448),
            },
        )
        self.assertIn(("整理数据（已完成）", 220, 221, "completed"), kinds)
        self.assertIn(("课程预习（已完成）", 244, 248, "completed"), kinds)
        self.assertIn(("午餐", 240, 244, "rest"), kinds)
        self.assertEqual(sum(1 for b in s1.busy if b.kind == "rest"), 15)
        # 每天 00:00–07:00 与 23:00–24:00 休息（7 天 × 2）
        for day in range(7):
            self.assertIn(("休息", day * 96, day * 96 + 28, "rest"), kinds)
            self.assertIn(("休息", day * 96 + 92, day * 96 + 96, "rest"), kinds)

    def test_make_scheduler_rule_argument(self):
        s = make_scheduler(rule="slack")
        self.assertEqual(s.rule, "slack")
        result = s.plan()
        self.assertEqual(result.rule, "slack")
        self.assertEqual(result.decisions[0].chosen_task_id, "report")
        with self.assertRaises(ValueError):
            make_scheduler(rule="bogus")


class ReplanTests(unittest.TestCase):
    def test_plan_is_pure_and_repeatable(self):
        scheduler = make_scheduler()
        first = scheduler.plan()
        before = [(t.id, t.done, t.remaining) for t in scheduler.tasks]
        second = scheduler.plan()
        self.assertEqual(first, second)
        self.assertEqual(first.blocks, second.blocks)
        self.assertEqual(first.metrics, second.metrics)
        self.assertEqual(first.decisions, second.decisions)
        self.assertEqual(before, [(t.id, t.done, t.remaining) for t in scheduler.tasks])
        self.assertEqual(scheduler.timeline.validate(), [])

    def test_add_busy_replans_only_future_and_discards_old_blocks(self):
        scheduler = make_scheduler()
        base = scheduler.plan()
        self.assertEqual(base.view_of("report").blocks, [(250, 258)])
        result = scheduler.add_busy("临时会议", 256, 260, kind="meeting")
        self.assertEqual(result.view_of("report").blocks, [])      # 旧排块丢弃
        self.assertEqual(result.view_of("english").blocks, [(248, 250)])  # 已排未完成也重排
        self.assertEqual(result.view_of("group").status, "blocked")
        self.assertEqual(result.view_of("clean").status, "done")
        self.assertEqual(result.view_of("clean").task.done, 1)     # done 不动
        self.assertEqual(result.rule, "deadline")
        # 再 plan 一次结果稳定，且没有“旧块+新块”叠加。
        again = scheduler.plan()
        self.assertEqual(again.blocks, result.blocks)
        self.assertEqual(len(again.blocks), len(result.blocks))
        self.assertEqual(scheduler.timeline.validate(), [])

        scheduler.set_rule("slack")
        slack = scheduler.plan()
        self.assertEqual(slack.rule, "slack")
        self.assertEqual(slack.view_of("report").blocks, [(248, 256)])
        self.assertEqual(slack.view_of("english").blocks, [(260, 262)])
        self.assertEqual(len([b for b in slack.busy if b.kind == "meeting"]), 1)
        self.assertEqual(slack.metrics["scheduled_tasks"], 6)

    def test_add_busy_overlapping_old_task_block_is_allowed(self):
        scheduler = make_scheduler()
        scheduler.plan()
        # 周三 14:00–15:00 与旧 english/report 块重叠，但不是已有忙块 → 允许，随后重排。
        result = scheduler.add_busy("插入的占用", 248, 252, kind="外出")
        self.assertEqual(result.view_of("english").status, "scheduled")
        for block in result.blocks:
            self.assertFalse(block.start < 252 and 248 < block.end, block)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(len([b for b in result.busy if b.kind == "外出"]), 1)

    def test_add_busy_conflicts_with_existing_busy_raises(self):
        scheduler = make_scheduler()
        scheduler.plan()
        original_len = len(scheduler.busy)
        conflicts = [
            (32, 35),    # 周一 08:00–08:45 地理信息系统原理
            (220, 221),  # 周三 07:00–07:15 整理数据（已完成）
            (240, 243),  # 周三 12:00–12:45 午餐（rest）
            (0, 5),      # 周一 00:00–01:15 休息
        ]
        for start, end in conflicts:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError) as ctx:
                    scheduler.add_busy("冲突占用", start, end, kind="外出")
                self.assertIn("重叠", str(ctx.exception))
                self.assertIn("占用", str(ctx.exception))
                self.assertEqual(len(scheduler.busy), original_len)
        # 合法占用成功后，同一个时间段再插一次必须因为与已有占用重叠而失败。
        scheduler.add_busy("第一次占用", 248, 252, kind="设备检修")
        with self.assertRaises(ValueError):
            scheduler.add_busy("第二次占用", 248, 252, kind="医院预约")
        self.assertEqual(len([b for b in scheduler.busy if b.kind == "设备检修"]), 1)


if __name__ == "__main__":
    unittest.main()
