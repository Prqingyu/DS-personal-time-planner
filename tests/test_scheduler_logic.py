"""调度算法专项：依赖解锁、环、连续/可拆分、late 诊断、跳过、release、partial、平局。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import Busy, Task  # noqa: E402
from src.scheduler import Scheduler  # noqa: E402
from tests.support import plan_invariants  # noqa: E402


def plan(tasks, busy=None, now=0, rule="deadline"):
    scheduler = Scheduler(tasks, busy or [], now=now, rule=rule)
    return scheduler, scheduler.plan()


class DependencyTests(unittest.TestCase):
    def test_dependency_unlocks_only_after_predecessor_completes(self):
        tasks = [
            Task("A", "A", 2, 20),
            Task("B", "B", 2, 20, deps=("A",)),
        ]
        scheduler, result = plan(tasks, now=0)
        self.assertEqual(result.view_of("A").blocks, [(0, 2)])
        self.assertEqual(result.view_of("B").blocks, [(2, 4)])
        self.assertEqual([d.chosen_task_id for d in result.decisions], ["A", "B"])
        self.assertEqual(result.view_of("B").status, "scheduled")
        self.assertEqual(scheduler.timeline.validate(), [])

    def test_demo_dependency_order_layout_after_review(self):
        from src.demo_data import make_scheduler

        for rule in ("deadline", "slack"):
            for with_meeting in (False, True):
                with self.subTest(rule=rule, meeting=with_meeting):
                    s = make_scheduler(rule=rule)
                    if with_meeting:
                        s.add_busy("临时会议", 256, 260, kind="meeting")
                    r = s.plan()
                    review = r.view_of("review")
                    layout = r.view_of("layout")
                    if layout.status == "scheduled":
                        review_end = max(end for _, end in review.blocks)
                        layout_start = min(start for start, _ in layout.blocks)
                        self.assertGreaterEqual(layout_start, review_end)
                    report = r.view_of("report")
                    group = r.view_of("group")
                    if group.status == "scheduled":
                        self.assertGreaterEqual(
                            min(start for start, _ in group.blocks),
                            max(end for _, end in report.blocks),
                        )

    def test_cycle_and_downstream_reasons(self):
        # A↔B 为环；C 依赖 B（环的下游）；D 独立。
        tasks = [
            Task("A", "A", 2, 100, deps=("B",)),
            Task("B", "B", 2, 100, deps=("A",)),
            Task("C", "C", 2, 100, deps=("B",)),
            Task("D", "D", 2, 100),
        ]
        scheduler, result = plan(tasks, now=0)
        view = {v.task.id: v for v in result.task_views}
        self.assertEqual(view["A"].status, "blocked")
        self.assertEqual(view["B"].status, "blocked")
        self.assertEqual(view["A"].reason, "循环依赖：A → B → A")
        self.assertEqual(view["B"].reason, "循环依赖：B → A → B")
        self.assertEqual(view["C"].status, "blocked")
        self.assertEqual(view["C"].reason, "前置任务无法排入")
        self.assertNotIn("循环依赖", view["C"].reason)
        for task_id in ("A", "B", "C"):
            self.assertEqual(view[task_id].blocks, [], task_id)
        self.assertEqual(view["D"].status, "scheduled")
        self.assertEqual(view["D"].blocks, [(0, 2)])
        self.assertEqual([v.task.id for v in result.unscheduled], ["A", "B", "C"])
        self.assertEqual(result.metrics["blocked_tasks"], 3)
        self.assertEqual(result.metrics["scheduled_tasks"], 1)
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_self_loop_cycle_reason(self):
        tasks = [
            Task("A", "A", 2, 100, deps=("A",)),
            Task("B", "B", 2, 100, deps=("A",)),
        ]
        _, result = plan(tasks, now=0)
        self.assertEqual(result.view_of("A").status, "blocked")
        self.assertEqual(result.view_of("A").reason, "循环依赖：A → A")
        self.assertEqual(result.view_of("B").status, "blocked")
        self.assertEqual(result.view_of("B").reason, "前置任务无法排入")

    def test_dependency_chain_below_cycle_all_blocked(self):
        tasks = [
            Task("A", "A", 1, 100, deps=("B",)),
            Task("B", "B", 1, 100, deps=("A",)),
            Task("C", "C", 1, 100, deps=("B",)),
            Task("D", "D", 1, 100, deps=("C",)),
        ]
        _, result = plan(tasks, now=0)
        self.assertEqual(result.view_of("C").reason, "前置任务无法排入")
        self.assertEqual(result.view_of("D").reason, "前置任务无法排入")
        self.assertEqual(result.blocks, [])
        self.assertEqual([v.task.id for v in result.unscheduled], ["A", "B", "C", "D"])

    def test_missing_dependency_is_blocked_with_warning(self):
        tasks = [
            Task("A", "A", 2, 100, deps=("ghost",)),
            Task("B", "B", 2, 100, deps=("A",)),
            Task("C", "C", 2, 100),
        ]
        scheduler, result = plan(tasks, now=0)
        self.assertEqual(result.view_of("A").status, "blocked")
        self.assertEqual(result.view_of("A").reason, "前置任务无法排入")
        self.assertEqual(result.view_of("B").reason, "前置任务无法排入")
        self.assertEqual(result.view_of("C").status, "scheduled")
        self.assertTrue(any("ghost" in w for w in result.warnings))
        self.assertEqual(result.view_of("A").blocks, [])
        self.assertEqual(scheduler.timeline.validate(), [])

    def test_overdue_dependency_blocks_downstream(self):
        tasks = [
            Task("A", "A", 2, 248),           # deadline <= now ⇒ 直接 late
            Task("B", "B", 2, 500, deps=("A",)),
            Task("C", "C", 2, 300),
        ]
        scheduler, result = plan(tasks, now=248)
        self.assertEqual(result.view_of("A").status, "late")
        self.assertEqual(result.view_of("A").reason, "截止时间已过")
        self.assertEqual(result.view_of("A").blocks, [])
        self.assertEqual(result.view_of("B").status, "blocked")
        self.assertEqual(result.view_of("B").reason, "前置任务无法排入")
        self.assertEqual(result.view_of("C").status, "scheduled")
        self.assertEqual(result.view_of("C").blocks, [(248, 250)])
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])


class ContinuousAndGapTests(unittest.TestCase):
    def test_continuous_task_skipped_now_then_placed_later(self):
        busy = [Busy("b", "课", 2, 4, "class")]
        tasks = [
            Task("c", "连续任务", 4, 20, difficulty=1, continuous=True),
            Task("s", "可拆分任务", 2, 20, difficulty=1, continuous=False),
        ]
        scheduler, result = plan(tasks, busy=busy, now=0)
        self.assertEqual(result.view_of("s").blocks, [(0, 2)])
        self.assertEqual(result.view_of("c").blocks, [(4, 8)])
        self.assertEqual(result.view_of("c").status, "scheduled")
        self.assertEqual(result.decisions[0].chosen_task_id, "s")
        self.assertEqual(result.decisions[0].at, 0)
        skipped_ids = [task_id for task_id, _ in result.decisions[0].skipped]
        self.assertEqual(skipped_ids, ["c"])
        self.assertIn("当前空档放不下", result.decisions[0].skipped[0][1])
        self.assertEqual(result.decisions[1].chosen_task_id, "c")
        self.assertEqual(result.decisions[1].at, 4)
        self.assertEqual(result.decisions[1].placed, (4, 8))
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_continuous_marked_late_when_no_big_enough_block(self):
        busy = [Busy("b", "课", 2, 4, "class")]
        tasks = [Task("c", "连续任务", 4, 3, continuous=True)]
        scheduler, result = plan(tasks, busy=busy, now=0)
        view = result.view_of("c")
        self.assertEqual(view.status, "late")
        self.assertEqual(view.reason, "截止前没有连续 1 小时空档")
        self.assertEqual(view.blocks, [])
        self.assertEqual(view.placed_slots, 0)
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_split_task_marked_late_when_slack_negative(self):
        busy = [Busy("b", "课", 2, 4, "class")]
        tasks = [Task("s", "可拆分", 3, 3)]
        scheduler, result = plan(tasks, busy=busy, now=0)
        view = result.view_of("s")
        self.assertEqual(view.status, "late")
        self.assertEqual(view.reason, "截止前可用时间不足")
        self.assertEqual(view.blocks, [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_split_task_spans_multiple_gaps(self):
        busy = [Busy("b", "会议", 2, 4, "meeting")]
        tasks = [Task("s", "可拆分", 6, 30)]
        scheduler, result = plan(tasks, busy=busy, now=0)
        self.assertEqual(result.view_of("s").blocks, [(0, 2), (4, 8)])
        self.assertEqual(result.view_of("s").status, "scheduled")
        self.assertEqual(result.view_of("s").placed_slots, 6)
        self.assertEqual([(d.at, d.placed) for d in result.decisions], [(0, (0, 2)), (4, (4, 8))])
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_partial_task_and_downstream_blocked(self):
        # A 先排 0–4 后被释放时间更晚、但 slack 更小的 U 抢走空档，剩 2 槽却只剩 1 槽可用。
        busy = [Busy("b", "占用", 4, 8, "class")]
        tasks = [
            Task("A", "A", 6, 14, difficulty=1),
            Task("U", "U", 5, 14, difficulty=1, release=8),
            Task("D", "D", 1, 500, deps=("A",)),
        ]
        scheduler, result = plan(tasks, busy=busy, now=0, rule="slack")
        a_view = result.view_of("A")
        u_view = result.view_of("U")
        d_view = result.view_of("D")
        self.assertEqual(a_view.status, "partial")
        self.assertEqual(a_view.placed_slots, 4)
        self.assertEqual(a_view.blocks, [(0, 4)])
        self.assertEqual(a_view.reason, "截止前可用时间不足")
        self.assertEqual(u_view.status, "scheduled")
        self.assertEqual(u_view.blocks, [(8, 13)])
        self.assertEqual(d_view.status, "blocked")
        self.assertEqual(d_view.reason, "前置任务无法排入")
        self.assertEqual(d_view.blocks, [])
        self.assertEqual(result.metrics["partial_tasks"], 1)
        self.assertEqual(result.metrics["late_tasks"], 0)
        self.assertEqual(result.metrics["blocked_tasks"], 1)
        self.assertEqual([v.task.id for v in result.unscheduled], ["A", "D"])
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_release_waits_for_its_slot_and_leaves_prefix_usable(self):
        tasks = [
            Task("r", "R", 2, 5, difficulty=3, continuous=True, release=3),
            Task("n", "N", 3, 5, difficulty=1),
        ]
        scheduler, result = plan(tasks, now=0, rule="deadline")
        self.assertEqual(result.view_of("r").blocks, [(3, 5)])
        self.assertEqual(result.view_of("n").blocks, [(0, 3)])
        self.assertEqual([d.chosen_task_id for d in result.decisions], ["n", "r"])
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])

    def test_release_after_deadline_gets_slack_minus_one(self):
        tasks = [
            Task("a", "A", 2, 10, release=20),  # max(pos, release)=20 >= deadline 10
            Task("b", "B", 2, 10),
        ]
        _, result = plan(tasks, now=0, rule="slack")
        a_view = result.view_of("a")
        b_view = result.view_of("b")
        self.assertEqual(a_view.status, "late")
        self.assertEqual(a_view.reason, "最早开始时间不早于截止时间")
        self.assertEqual(a_view.blocks, [])
        self.assertEqual(b_view.status, "scheduled")
        self.assertEqual(b_view.blocks, [(0, 2)])
        decision = result.decisions[0]
        self.assertEqual(decision.chosen_task_id, "b")
        entry_a = next(e for e in decision.candidates if e.task_id == "a")
        self.assertEqual(entry_a.slack, -1)
        self.assertLess(entry_a.key, next(e.key for e in decision.candidates if e.task_id == "b"))

    def test_horizon_end_boundary_never_places_beyond_week(self):
        tasks = [
            Task("ok", "能排", 2, 673, continuous=True),   # deadline 超周末，但 670–672 有 2 槽
            Task("no", "排不下", 3, 673, continuous=True),  # 只剩 2 槽（周末边界），不够
        ]
        scheduler, result = plan(tasks, now=670)
        self.assertEqual(result.view_of("ok").blocks, [(670, 672)])
        self.assertEqual(result.view_of("no").status, "late")
        self.assertEqual(result.view_of("no").reason, "截止前没有连续 0.75 小时空档")
        self.assertTrue(all(b.end <= 672 for b in result.blocks))
        self.assertEqual(scheduler.timeline.validate(), [])
        self.assertEqual(plan_invariants(scheduler, result), [])


class PriorityTieTests(unittest.TestCase):
    def test_edf_and_slack_use_importance_then_difficulty_as_tiebreak(self):
        tasks = [
            Task("z", "Z", 2, 10, difficulty=3, importance=1),
            Task("a", "A", 2, 10, difficulty=1, importance=5),
            Task("m", "M", 2, 10, difficulty=3, importance=5),
        ]
        for rule in ("deadline", "slack"):
            with self.subTest(rule=rule):
                _, result = plan(tasks, now=0, rule=rule)
                self.assertEqual([d.chosen_task_id for d in result.decisions], ["m", "a", "z"])
                self.assertEqual(result.view_of("m").blocks, [(0, 2)])
                self.assertEqual(result.view_of("a").blocks, [(2, 4)])
                self.assertEqual(result.view_of("z").blocks, [(4, 6)])
                first = result.decisions[0]
                self.assertEqual([e.task_id for e in first.candidates], ["m", "a", "z"])

    def test_id_is_final_tiebreak(self):
        tasks = [
            Task("b", "B", 1, 10, difficulty=1),
            Task("a", "A", 1, 10, difficulty=1),
            Task("c", "C", 1, 10, difficulty=1),
        ]
        for rule in ("deadline", "slack"):
            with self.subTest(rule=rule):
                _, result = plan(tasks, now=0, rule=rule)
                self.assertEqual([d.chosen_task_id for d in result.decisions], ["a", "b", "c"])

    def test_deadline_key_is_first_under_edf(self):
        tasks = [
            Task("late_deadline", "晚截止", 2, 20, difficulty=3),
            Task("early_deadline", "早截止", 2, 10, difficulty=1),
        ]
        _, result = plan(tasks, now=0, rule="deadline")
        self.assertEqual([d.chosen_task_id for d in result.decisions], ["early_deadline", "late_deadline"])


if __name__ == "__main__":
    unittest.main()
