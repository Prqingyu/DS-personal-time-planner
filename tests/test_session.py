"""后端服务门面 PlanSession / SessionSnapshot 的契约测试。"""

from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import models  # noqa: E402
from src import session as session_mod  # noqa: E402
from src.models import PlanResult  # noqa: E402
from src.rules import rule_options as registry_rule_options  # noqa: E402
from src.session import (  # noqa: E402
    PRESET_STATES,
    GraphViewData,
    PlanSession,
    SessionSnapshot,
    TimelineNodeView,
)
from src.timeline import Timeline  # noqa: E402


class SessionTestBase(unittest.TestCase):
    def assert_timeline_matches(self, snapshot: SessionSnapshot) -> None:
        """用独立的 Timeline 重建（busy + task blocks）并逐结点比对快照。"""
        rebuilt = Timeline(list(snapshot.busy), 672)
        for block in snapshot.blocks:
            rebuilt.mark(block.start, block.end, "task", block.task_id)
        expected = list(rebuilt.iter_nodes())
        nodes = snapshot.timeline_nodes
        self.assertEqual(len(nodes), len(expected))
        self.assertEqual(snapshot.total_chain_nodes, len(nodes))
        if not nodes:
            return
        self.assertIsNone(nodes[0].prev)
        self.assertIsNone(nodes[-1].next)
        expected_start = 0
        for index, (view, node) in enumerate(zip(nodes, expected)):
            with self.subTest(node=index):
                self.assertIsInstance(view, TimelineNodeView)
                self.assertEqual(view.index, index)
                self.assertEqual((view.start, view.end, view.kind, view.ref),
                                 (node.start, node.end, node.kind, node.ref))
                self.assertEqual(view.start, expected_start)
                self.assertGreater(view.end, view.start)
                expected_start = view.end
                if index > 0:
                    self.assertIs(view.prev, nodes[index - 1])
                else:
                    self.assertIsNone(view.prev)
                if index + 1 < len(nodes):
                    self.assertIs(view.next, nodes[index + 1])
                else:
                    self.assertIsNone(view.next)
        self.assertEqual(expected_start, 672)


class SnapshotFieldTests(SessionTestBase):
    def test_initial_snapshot_has_all_fields_and_contract_values(self):
        session = PlanSession()
        snapshot = session.snapshot()
        self.assertIsInstance(snapshot, SessionSnapshot)
        self.assertIsInstance(snapshot, PlanResult)
        self.assertFalse(hasattr(session, "sched"))
        self.assertFalse(hasattr(session, "scheduler"))
        names = {field.name for field in dataclasses.fields(SessionSnapshot)}
        self.assertTrue({
            "rule", "now", "blocks", "task_views", "decisions", "unscheduled",
            "metrics", "warnings", "busy", "tasks", "rule_options",
            "timeline_nodes", "total_chain_nodes", "graph", "last_added_task_id",
            "rule_label",
        } <= names)
        self.assertEqual(PRESET_STATES, ("initial", "meeting", "slack"))

        self.assertEqual((snapshot.rule, snapshot.now), ("deadline", 248))
        self.assertEqual(snapshot.rule_label, "截止时间优先")
        self.assertIsInstance(snapshot.tasks, tuple)
        self.assertEqual(len(snapshot.tasks), 7)
        self.assertEqual(snapshot.tasks, tuple(view.task for view in snapshot.task_views))
        self.assertEqual(len(snapshot.task_views), 7)
        self.assertEqual(len(snapshot.blocks), 6)
        self.assertEqual(len(snapshot.decisions), 6)
        self.assertEqual(snapshot.unscheduled, [])
        self.assertEqual(len(snapshot.busy), 29)
        self.assertEqual(snapshot.metrics["scheduled_tasks"], 6)
        self.assertEqual(snapshot.metrics["done_tasks"], 1)
        self.assertEqual(snapshot.metrics["free_minutes"], 3525)
        self.assertEqual(snapshot.warnings, [])
        self.assertIsNone(snapshot.last_added_task_id)
        self.assertEqual(snapshot.metrics["rule_label"], snapshot.rule_label)

        self.assertEqual(len(snapshot.rule_options), 2)
        self.assertEqual([opt.id for opt in snapshot.rule_options], ["deadline", "slack"])
        self.assertEqual(tuple(snapshot.rule_options), registry_rule_options())
        self.assertEqual(
            [(opt.id, opt.label, opt.short, opt.hint) for opt in snapshot.rule_options],
            [
                ("deadline", "截止时间优先", "截止时间", "截止早的先做，同截止时重要度高先，再看难度"),
                ("slack", "时间裕量优先", "时间裕量",
                 "裕量 = 截止前可用时间 − 剩余时长，越小越先做"),
            ],
        )
        self.assertEqual(snapshot.view_of("report").task.title, "遥感报告")
        self.assertIn("report", snapshot.views_by_id())

        # v10：展示元数据随快照走（规则助记 / 键文本 / 候选键都从 RuleSpec 取）。
        presentation = snapshot.rule_presentation
        self.assertIsNotNone(presentation)
        self.assertEqual(presentation.mnemonic, "EDF: 先看截止")
        first_entry = snapshot.decisions[0].heap_before[0]
        self.assertEqual(presentation.heap_text(first_entry),
                         f"截止 {models.format_clock(first_entry.deadline)}")
        self.assertIn("截止", presentation.candidate_text(first_entry))
        self.assertIn("截止", presentation.keyline)
        slack_snapshot = session_mod.PlanSession().set_rule("slack")
        self.assertEqual(slack_snapshot.rule_presentation.mnemonic, "SLACK: 先看裕量")
        slack_entry = slack_snapshot.decisions[0].heap_before[0]
        self.assertEqual(slack_snapshot.rule_presentation.heap_text(slack_entry),
                         f"裕 {slack_entry.slack_minutes} 分")
        self.assertIn("裕", slack_snapshot.rule_presentation.candidate_text(slack_entry))

        # v10：界面展示口径只有一份——服务层把这些换算 / 文案从 models 转出，
        # app.py 不再自留一份 96 / 672、状态名或 kind 名。
        self.assertEqual(session_mod.SLOTS_PER_DAY, models.SLOTS_PER_DAY)
        self.assertEqual(session_mod.WEEK_SLOTS, models.WEEK_SLOTS)
        self.assertEqual(session_mod.DAY_START_SLOT, 28)
        self.assertEqual(session_mod.DAY_END_SLOT, 92)
        self.assertIs(session_mod.DAYS, models.DAY_NAMES_CN)
        self.assertEqual(set(session_mod.STATUS_LABELS), set(models.VIEW_STATUSES))
        for slot in range(0, 673):
            self.assertEqual(session_mod.slot_time(slot), models.format_clock(slot))
            self.assertEqual(session_mod.slot_day(slot), slot // models.SLOTS_PER_DAY)
        self.assertEqual(session_mod.slot_time(-1), "23:45")
        self.assertEqual(session_mod.day_time(248), "周三 14:00")
        self.assertEqual(session_mod.day_time(672), "第8天 00:00")
        self.assertEqual(session_mod.fmt_duration(45), "45 分钟")
        self.assertEqual(session_mod.fmt_duration(60), "1 小时")
        self.assertEqual(session_mod.fmt_duration(90), "1 小时 30 分")
        self.assertEqual(session_mod.kind_label("class"), "课程")
        self.assertEqual(session_mod.kind_label("meeting"), "会议")
        self.assertEqual(session_mod.kind_label("custom"), "其他占用")
        self.assertEqual(session_mod.kind_label("设备检修"), "设备检修")
        self.assertEqual(session_mod.kind_label(None), "其他占用")
        self.assertEqual(session_mod.parse_day_time(2, "16"), 256)
        self.assertEqual(session_mod.parse_day_time(2, "16:00"), 256)
        self.assertEqual(session_mod.parse_day_time(2, "16：30"), 258)
        self.assertEqual(session_mod.parse_day_time(0, "00:00"), 0)
        for bad in ("", "24:00", "16:10", "abc", "16:00:00"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    session_mod.parse_day_time(2, bad)

    def test_timeline_nodes_are_real_wrappers_for_the_whole_week(self):
        snapshot = PlanSession().snapshot()
        self.assert_timeline_matches(snapshot)
        nodes = snapshot.timeline_nodes
        self.assertIsInstance(nodes, tuple)
        self.assertEqual(snapshot.total_chain_nodes, len(nodes))
        self.assertEqual((nodes[0].start, nodes[-1].end), (0, 672))
        self.assertEqual(nodes[0].kind, "rest")
        self.assertEqual(nodes[-1].kind, "rest")
        self.assertEqual(len(nodes), 54)
        # 整周不只当前周三：含更早的周一/周二和更晚的周四..周日 / task / 各种 busy kind。
        self.assertTrue(any(node.start < 192 for node in nodes))
        self.assertTrue(any(node.start >= 288 for node in nodes))
        self.assertTrue(any(node.kind == "task" for node in nodes))
        self.assertTrue(any(node.kind == "class" for node in nodes))
        self.assertTrue(all(isinstance(node, TimelineNodeView) for node in nodes))

    def test_graph_view_initial_demo(self):
        snapshot = PlanSession().snapshot()
        graph = snapshot.graph
        self.assertIsInstance(graph, GraphViewData)
        self.assertEqual(len(graph.nodes), 7)
        self.assertEqual(len(graph.edges), 4)
        self.assertEqual(
            set(graph.edges),
            {("clean", "report"), ("clean", "chart"), ("review", "layout"), ("report", "group")},
        )
        self.assertEqual(graph.cycle_nodes, ())
        self.assertEqual(len(graph.topo), 7)
        self.assertEqual(set(graph.topo), {task.id for task in snapshot.tasks})
        pos = {name: i for i, name in enumerate(graph.topo)}
        for u, v in graph.edges:
            self.assertLess(pos[u], pos[v])
        self.assertEqual(graph.topo, ("clean", "english", "review", "report", "chart", "layout", "group"))
        self.assertEqual(graph.adjacency["clean"], ("report", "chart"))
        self.assertEqual(graph.adjacency["review"], ("layout",))
        self.assertEqual(graph.adjacency["report"], ("group",))
        for task in snapshot.tasks:
            self.assertIn(task.id, graph.adjacency)
            self.assertIsInstance(graph.adjacency[task.id], tuple)
        nodes = {node.id: node for node in graph.nodes}
        self.assertEqual(len(nodes), 7)
        self.assertEqual(nodes["report"].title, "遥感报告")
        self.assertEqual(nodes["report"].status, "scheduled")
        self.assertEqual((nodes["report"].remaining_deps, nodes["report"].total_deps,
                          nodes["report"].layer), (0, 1, 1))
        self.assertEqual((nodes["clean"].status, nodes["clean"].remaining_deps,
                          nodes["clean"].total_deps, nodes["clean"].layer), ("done", 0, 0, 0))
        self.assertEqual((nodes["english"].layer, nodes["chart"].layer, nodes["review"].layer),
                         (0, 1, 0))
        self.assertEqual((nodes["layout"].remaining_deps, nodes["layout"].total_deps,
                          nodes["layout"].layer), (1, 1, 1))
        self.assertEqual((nodes["group"].remaining_deps, nodes["group"].total_deps,
                          nodes["group"].layer), (1, 1, 2))

    def test_snapshot_is_self_contained_and_does_not_require_core_imports(self):
        snapshot = PlanSession().snapshot()
        # 只通过 snapshot 的属性就能完成旧 UI 需要的读取。
        for attr in ("rule", "now", "tasks", "rule_options", "timeline_nodes",
                     "total_chain_nodes", "graph", "blocks", "task_views",
                     "decisions", "unscheduled", "metrics", "warnings", "busy",
                     "last_added_task_id", "rule_label"):
            self.assertTrue(hasattr(snapshot, attr), attr)
        for task in snapshot.tasks:
            self.assertTrue(hasattr(task, "id") and hasattr(task, "title"))
            self.assertTrue(hasattr(task, "deps") and hasattr(task, "done"))
        for view in snapshot.task_views:
            self.assertTrue(hasattr(view, "status") and hasattr(view, "reason"))
            self.assertTrue(hasattr(view, "blocks") and hasattr(view, "placed_slots"))
        for node in snapshot.timeline_nodes:
            self.assertTrue(hasattr(node, "prev") and hasattr(node, "next"))
        for node in snapshot.graph.nodes:
            for attr in ("id", "title", "status", "remaining_deps", "total_deps", "layer"):
                self.assertTrue(hasattr(node, attr))

        # 快照是深拷贝：改旧快照不会回写到活动会话，也不会被下一次 plan 看到。
        session = PlanSession()
        old = session.snapshot()
        reference = session.snapshot()
        rest = next(b for b in old.busy if b.kind == "rest" and b.start >= old.now)
        self.assertEqual((rest.id, rest.start, rest.end), ("rest-wed-pm", 284, 288))
        rest.kind = "free"  # 若共享同一对象，就会把休息段伪装成可排空闲
        old.tasks[-1].title = "旧快照的改名"
        old.task_views[-1].status = "late"
        old.blocks[0].start = 0
        old.decisions[0].chosen_title = "旧快照的改名"
        old.metrics["scheduled_tasks"] = -1
        old.rule = "slack"

        self.assertEqual(session.snapshot().rule, reference.rule)
        self.assertEqual(session.snapshot().tasks, reference.tasks)
        self.assertEqual(session.snapshot().task_views, reference.task_views)
        self.assertEqual(session.snapshot().blocks, reference.blocks)
        self.assertEqual(session.snapshot().decisions, reference.decisions)
        self.assertEqual(session.snapshot().metrics, reference.metrics)
        self.assertNotEqual(session.snapshot().busy, old.busy)

        # 被改过的周三 23:00–24:00 rest 段若回流，release=284、deadline=288 的 1 槽任务会排进 284；
        # 正常 rest 段仍在时应排不进，状态为 late。
        after = session.add_task(title="隔离检查", duration=1, deadline=288, release=284)
        self.assertEqual(after.view_of("t1").status, "late")
        self.assertEqual(after.blocks, reference.blocks)
        self.assert_timeline_matches(after)


class SessionOperationTests(SessionTestBase):
    def test_set_rule_returns_new_snapshot_and_does_not_mutate_old(self):
        session = PlanSession()
        before = session.snapshot()
        after = session.set_rule("slack")
        self.assertIsNot(after, before)
        self.assertEqual(before.rule, "deadline")
        self.assertEqual(after.rule, "slack")
        self.assertEqual(after.rule_label, "时间裕量优先")
        self.assertEqual(before.decisions[0].chosen_task_id, "english")
        self.assertEqual(after.decisions[0].chosen_task_id, "report")
        self.assertEqual(after.view_of("report").blocks, [(248, 256)])
        self.assertEqual(after.view_of("english").blocks, [(256, 258)])
        self.assertIsNone(after.last_added_task_id)
        self.assertEqual(after.metrics["scheduled_tasks"], 6)
        self.assert_timeline_matches(after)
        self.assertEqual(session.snapshot().rule, "slack")
        self.assertEqual(session.snapshot().decisions[0].chosen_task_id, "report")

        count_before = session.snapshot()
        with self.assertRaises(ValueError) as ctx:
            session.set_rule("bogus")
        self.assertIn("未知规则", str(ctx.exception))
        self.assertEqual(session.snapshot().rule, "slack")
        self.assertEqual(session.snapshot().metrics, count_before.metrics)
        self.assertEqual(session.snapshot().blocks, count_before.blocks)

    def test_add_busy_generic_kinds_return_new_snapshot(self):
        session = PlanSession()
        before = session.snapshot()
        after = session.add_busy("设备检修", 256, 260, kind="设备检修")
        self.assertIsNot(after, before)
        self.assertEqual(after.rule, "deadline")
        self.assertIsNone(after.last_added_task_id)
        self.assertEqual(len(after.busy), len(before.busy) + 1)
        added = after.busy[-1]
        self.assertEqual((added.id, added.title, added.start, added.end, added.kind),
                         ("busy-1", "设备检修", 256, 260, "设备检修"))
        self.assertEqual(len(before.busy), 29)  # 旧快照不被修改
        self.assertEqual(after.view_of("report").status, "late")
        self.assertEqual(after.view_of("group").status, "blocked")
        for block in after.blocks:
            self.assertFalse(block.start < 260 and 256 < block.end)
        self.assertTrue(any(n.kind == "设备检修" and n.ref == "busy-1" and n.start == 256
                            for n in after.timeline_nodes))
        self.assert_timeline_matches(after)
        self.assertEqual(session.snapshot().busy[-1].kind, "设备检修")

        # 第二个非会议占用（医院预约）连续添加也工作，kind 原样保留。
        after2 = session.add_busy("医院预约", 616, 620, kind="医院预约")
        self.assertEqual([b.id for b in after2.busy[-2:]], ["busy-1", "busy-2"])
        self.assertEqual(after2.busy[-1].kind, "医院预约")
        self.assertTrue(any(n.kind == "医院预约" and n.ref == "busy-2"
                            for n in after2.timeline_nodes))
        self.assert_timeline_matches(after2)

        # 失败不污染：与课表重叠 / 空 kind / 空标题 / Timeline 内部保留字。
        stable = session.snapshot()
        for call in (
            lambda: session.add_busy("冲突", 32, 35, kind="外出"),
            lambda: session.add_busy("空 kind", 600, 604, kind="   "),
            lambda: session.add_busy("   ", 600, 604, kind="外出"),
            lambda: session.add_busy("保留1", 616, 620, kind="free"),
            lambda: session.add_busy("保留2", 616, 620, kind="task"),
            lambda: session.add_busy("保留3", 616, 620, kind="FREE"),
            lambda: session.add_busy("保留4", 616, 620, kind="  Task "),
        ):
            with self.assertRaises(ValueError):
                call()
            current = session.snapshot()
            self.assertEqual(current.metrics, stable.metrics)
            self.assertEqual(current.blocks, stable.blocks)
            self.assertEqual([b.id for b in current.busy], [b.id for b in stable.busy])
            self.assertEqual(current.timeline_nodes, stable.timeline_nodes)
        for kind in ("free", "task", "FREE", "  Task "):
            with self.subTest(reserved_kind=kind):
                with self.assertRaises(ValueError) as ctx:
                    session.add_busy("保留词", 616, 620, kind=kind)
                self.assertIn("保留给时间轴内部，不能作为占用类别", str(ctx.exception))
                self.assertEqual(session.snapshot().busy, stable.busy)

    def test_reset_presets_rebuild_clean_state(self):
        session = PlanSession()
        initial = session.snapshot()

        meeting = session.reset("meeting")
        self.assertEqual(meeting.rule, "deadline")
        self.assertEqual(len(meeting.tasks), 7)
        self.assertEqual(len(meeting.busy), 30)
        self.assertEqual(
            (meeting.busy[-1].id, meeting.busy[-1].title, meeting.busy[-1].kind,
             meeting.busy[-1].start, meeting.busy[-1].end),
            ("busy-1", "临时会议", "meeting", 256, 260),
        )
        self.assertEqual(meeting.view_of("report").status, "late")
        self.assertEqual(meeting.view_of("group").status, "blocked")
        self.assertEqual(meeting.metrics["scheduled_tasks"], 4)
        self.assertEqual(meeting.metrics["free_minutes"], 3615)
        self.assertEqual((len(meeting.timeline_nodes), meeting.total_chain_nodes), (54, 54))
        self.assertIsNone(meeting.last_added_task_id)
        self.assert_timeline_matches(meeting)

        slack = session.reset("slack")
        self.assertEqual(slack.rule, "slack")
        self.assertEqual(len(slack.busy), 30)
        self.assertEqual(slack.busy[-1].kind, "meeting")
        self.assertEqual(slack.view_of("report").blocks, [(248, 256)])
        self.assertEqual(slack.view_of("english").blocks, [(260, 262)])
        self.assertEqual(slack.metrics["scheduled_tasks"], 6)
        self.assertEqual(slack.metrics["free_minutes"], 3465)
        self.assertEqual(slack.rule_label, "时间裕量优先")
        self.assertEqual((len(slack.timeline_nodes), slack.total_chain_nodes), (55, 55))
        self.assert_timeline_matches(slack)

        back = session.reset("initial")
        self.assertEqual(back.rule, "deadline")
        self.assertEqual(len(back.tasks), 7)
        self.assertEqual(len(back.busy), 29)
        self.assertEqual((len(initial.timeline_nodes), initial.total_chain_nodes), (54, 54))
        self.assertEqual(back.blocks, initial.blocks)
        self.assertEqual(back.metrics, initial.metrics)
        self.assertEqual(back.timeline_nodes, initial.timeline_nodes)
        self.assertEqual(back.unscheduled, [])

        # 重置会丢掉之后加的 task / busy，回到干净演示数据。
        session.reset("slack")
        session.add_busy("外出", 616, 620, kind="外出")  # 周日 10:00–11:00，空闲
        session.add_task(title="临时", duration=1, deadline=660)
        self.assertEqual(len(session.snapshot().tasks), 8)
        fresh = session.reset("initial")
        self.assertEqual(len(fresh.tasks), 7)
        self.assertEqual([t.id for t in fresh.tasks],
                         ["clean", "report", "english", "chart", "review", "layout", "group"])
        self.assertEqual(len(fresh.busy), 29)
        self.assertEqual([b.kind for b in fresh.busy].count("外出"), 0)
        self.assertEqual(fresh.metrics, initial.metrics)

        # 未知 state 抛 ValueError 且不改变当前会话。
        stable = session.snapshot()
        with self.assertRaises(ValueError):
            session.reset("unknown-state")
        self.assertEqual(session.snapshot().metrics, stable.metrics)
        self.assertEqual(session.snapshot().rule, stable.rule)

    def test_timeline_and_graph_follow_state_changes(self):
        session = PlanSession()
        meeting = session.reset("meeting")
        self.assertTrue(any(n.kind == "meeting" and n.ref == "busy-1" for n in meeting.timeline_nodes))
        graph = meeting.graph
        self.assertIsNotNone(graph)
        nodes = {n.id: n for n in graph.nodes}
        self.assertEqual(nodes["report"].status, "late")
        self.assertEqual(nodes["group"].status, "blocked")
        # 图结构（所有任务与依赖）仍是 7 点/4 边，不随状态变化。
        self.assertEqual(len(graph.nodes), 7)
        self.assertEqual(len(graph.edges), 4)
        self.assertEqual(graph.cycle_nodes, ())
        slack = session.set_rule("slack")
        self.assertEqual([n.id for n in slack.graph.nodes], [n.id for n in graph.nodes])
        self.assertEqual(slack.graph.edges, graph.edges)
        self.assertEqual(slack.graph.adjacency, graph.adjacency)
        self.assertEqual(slack.graph.topo, graph.topo)


class AddTaskTests(SessionTestBase):
    def test_add_task_auto_id_fields_graph_and_last_added(self):
        session = PlanSession()
        base = session.snapshot()
        result = session.add_task(
            title="新任务",
            duration=3,
            deadline=360,
            difficulty=2,
            importance=5,
            continuous=False,
            deps=("review",),
            release=248,
            category="科研",
            done=0,
        )
        self.assertEqual(result.last_added_task_id, "t1")
        self.assertEqual(len(result.tasks), 8)
        self.assertEqual(result.tasks[-1].id, "t1")
        task = result.tasks[-1]
        self.assertEqual((task.title, task.duration, task.deadline, task.difficulty, task.importance,
                          task.continuous, task.deps, task.release, task.category, task.done),
                         ("新任务", 3, 360, 2, 5, False, ("review",), 248, "科研", 0))
        self.assertIsNotNone(result.view_of("t1"))
        self.assertEqual(len(base.tasks), 7)
        self.assertIsNone(base.view_of("t1"))
        self.assertEqual(session.snapshot().tasks[-1].id, "t1")
        self.assertIsNone(session.snapshot().last_added_task_id)
        self.assertEqual(session.snapshot().task_views, result.task_views)
        self.assert_timeline_matches(result)

        # graph 随新任务增长，并出现 review → t1 的边；t1 层深 = review 的层深 + 1。
        graph = result.graph
        self.assertEqual(len(graph.nodes), 8)
        self.assertIn(("review", "t1"), graph.edges)
        self.assertIn("t1", graph.adjacency["review"])
        node = {n.id: n for n in graph.nodes}["t1"]
        self.assertEqual((node.title, node.total_deps, node.remaining_deps, node.layer),
                         ("新任务", 1, 1, 1))
        self.assertEqual(len(result.blocks), len(session.snapshot().blocks))

        # 第二次自动 id = t2；显式 id 也接受（唯一即可）。
        second = session.add_task(title="第二", duration=1, deadline=400)
        self.assertEqual(second.last_added_task_id, "t2")
        self.assertTrue(second.tasks[-1].continuous)   # add_task 默认 continuous=True
        self.assertEqual((second.tasks[-1].difficulty, second.tasks[-1].category,
                          second.tasks[-1].deps, second.tasks[-1].done), (1, "", (), 0))
        self.assertEqual(second.tasks[-1].importance, 3)
        explicit = session.add_task(id="自定义-id", title="显式", duration=1, deadline=400)
        self.assertEqual(explicit.last_added_task_id, "自定义-id")
        self.assertIn("自定义-id", [t.id for t in explicit.tasks])
        self.assertEqual(session.snapshot().last_added_task_id, None)

    def test_add_task_failure_does_not_pollute_state_or_consume_id(self):
        session = PlanSession()
        base = session.snapshot()
        bad_kwargs = [
            dict(title="坏", duration=0, deadline=100),
            dict(title="坏", duration=-1, deadline=100),
            dict(title="坏", duration="3", deadline=100),
            dict(title="坏", duration=2, deadline=100, difficulty=4),
            dict(title="坏", duration=2, deadline=100, difficulty=0),
            dict(title="坏", duration=2, deadline=100, importance=0),
            dict(title="坏", duration=2, deadline=100, importance=6),
            dict(title="坏", duration=2, deadline=100, importance=True),
            dict(title="坏", duration=2, deadline=100, done=-1),
            dict(title="坏", duration=2, deadline=100, continuous="yes"),
            dict(title="坏", duration=2, deadline=100, release=-1),
            dict(title="坏", duration=2, deadline=100, id=""),
            dict(title="坏", duration=2, deadline=100, id="   "),
            dict(title="", duration=2, deadline=100),
            dict(title="   ", duration=2, deadline=100),
            dict(title=None, duration=2, deadline=100),
            dict(title="坏", duration=2, deadline=100, deps="review"),
            dict(title="坏", duration=2, deadline=100, deps=("review", "review")),  # 重复合法，不应失败
        ]
        for kwargs in bad_kwargs[:-1]:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    session.add_task(**kwargs)
                current = session.snapshot()
                self.assertEqual(len(current.tasks), len(base.tasks))
                self.assertEqual([t.id for t in current.tasks], [t.id for t in base.tasks])
                self.assertEqual(current.blocks, base.blocks)
                self.assertEqual(current.metrics, base.metrics)
                self.assertEqual(current.decisions, base.decisions)
                self.assertIsNone(current.last_added_task_id)
                self.assertEqual(current.timeline_nodes, base.timeline_nodes)

        # 失败的尝试没有占用 id：第一次成功的自动 id 仍是 t1。
        first = session.add_task(title="合法", duration=1, deadline=300)
        self.assertEqual(first.last_added_task_id, "t1")
        # 重复 id 的失败不改变任何状态。
        stable = session.snapshot()
        with self.assertRaises(ValueError):
            session.add_task(id="t1", title="重复", duration=1, deadline=300)
        self.assertEqual(session.snapshot().task_views, stable.task_views)
        self.assertEqual(session.snapshot().metrics, stable.metrics)
        # 重复依赖是合法输入（会去重处理），不会抛错。
        dup_deps = session.add_task(title="重复依赖", duration=1, deadline=300,
                                    deps=("review", "review"))
        self.assertEqual(dup_deps.last_added_task_id, "t2")
        self.assertEqual(dup_deps.tasks[-1].deps, ("review",))

    def test_add_task_handles_cycles_and_layers_safely(self):
        session = PlanSession()
        session.add_task(id="甲", title="甲", duration=1, deadline=400, deps=("乙",))
        result = session.add_task(id="乙", title="乙", duration=1, deadline=400, deps=("甲",))
        graph = result.graph
        self.assertEqual(set(graph.cycle_nodes), {"甲", "乙"})
        self.assertTrue(all(isinstance(node.layer, int) and node.layer >= 0 for node in graph.nodes))
        self.assertTrue(all(node.total_deps == 1 for node in graph.nodes if node.id in ("甲", "乙")))
        statuses = {n.id: n.status for n in graph.nodes}
        self.assertEqual((statuses["甲"], statuses["乙"]), ("blocked", "blocked"))
        self.assertIn("循环依赖", result.view_of("甲").reason)
        self.assertEqual(len(graph.topo), 7)  # 原演示的 7 个任务仍可拓扑排序

        # 已完成任务自己声明的 deps 不参与调度，图视图不能再造出假环。
        done_dep = PlanSession()
        done_dep.add_task(id="A", title="done A", duration=1, deadline=500,
                          done=1, deps=("B",))
        after_b = done_dep.add_task(id="B", title="B", duration=1, deadline=500,
                                    deps=("A",))
        g = after_b.graph
        self.assertNotIn(("B", "A"), g.edges)  # A 已完成，它的 deps 不再约束
        self.assertIn(("A", "B"), g.edges)
        self.assertEqual(g.cycle_nodes, ())
        self.assertEqual(len(g.topo), len(after_b.tasks))
        pos = {tid: i for i, tid in enumerate(g.topo)}
        self.assertLess(pos["A"], pos["B"])
        nodes = {n.id: n for n in g.nodes}
        self.assertEqual(nodes["A"].status, "done")
        self.assertEqual(nodes["A"].remaining_deps, 0)
        self.assertEqual(after_b.view_of("B").status, "scheduled")


class CustomDataPathTests(SessionTestBase):
    def test_empty_tasks_graph_is_empty_object_and_path_is_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "custom.json"
            payload = {"now": "Mon 08:00", "tasks": [], "busy": []}
            path.write_text(json.dumps(payload), encoding="utf-8")
            session = PlanSession(data_path=path)
            snapshot = session.snapshot()
            self.assertEqual(snapshot.rule, "deadline")
            self.assertEqual(snapshot.now, 32)
            self.assertEqual(snapshot.tasks, ())
            self.assertEqual(snapshot.task_views, [])
            self.assertEqual(snapshot.blocks, [])
            self.assertEqual(snapshot.decisions, [])
            self.assertEqual(snapshot.unscheduled, [])
            self.assertEqual(len(snapshot.rule_options), 2)
            self.assertIsInstance(snapshot.graph, GraphViewData)
            self.assertEqual(snapshot.graph.nodes, ())
            self.assertEqual(snapshot.graph.edges, ())
            self.assertEqual(snapshot.graph.adjacency, {})
            self.assertEqual(snapshot.graph.topo, ())
            self.assertEqual(snapshot.graph.cycle_nodes, ())
            self.assertEqual(snapshot.total_chain_nodes, len(snapshot.timeline_nodes))
            self.assertEqual(snapshot.timeline_nodes[0].start, 0)
            self.assertEqual(snapshot.timeline_nodes[-1].end, 672)
            self.assert_timeline_matches(snapshot)

            after_busy = session.add_busy("停电", 40, 48, kind="停电")
            self.assertEqual(after_busy.busy[-1].kind, "停电")
            self.assertEqual(after_busy.graph.nodes, ())
            self.assertEqual(after_busy.tasks, ())
            self.assert_timeline_matches(after_busy)

            added = session.add_task(title="自习", duration=2, deadline=96)
            self.assertEqual(added.last_added_task_id, "t1")
            self.assertEqual(len(added.tasks), 1)
            self.assertEqual(len(added.graph.nodes), 1)
            self.assertEqual(added.graph.edges, ())
            self.assertEqual(added.graph.topo, ("t1",))
            self.assertEqual(added.graph.adjacency, {"t1": ()})
            self.assertEqual(added.graph.nodes[0].layer, 0)

            reset = session.reset("initial")
            self.assertEqual(reset.tasks, ())
            self.assertEqual(reset.now, 32)
            self.assertEqual(reset.busy, [])

            # JSON 里的 busy 也走 Busy 校验：带 Timeline 内部保留 kind 的
            # 演示/自定义数据在 PlanSession 初始化时即被拒绝（不污染任何会话状态）。
            for reserved_kind in ("free", "task", "FREE", " task "):
                with self.subTest(json_kind=reserved_kind):
                    bad_payload = {
                        "now": "Mon 08:00",
                        "tasks": [],
                        "busy": [{
                            "id": "b", "title": "占用", "start": "Mon 10:00",
                            "end": "Mon 11:00", "kind": reserved_kind,
                        }],
                    }
                    bad_path = Path(tmp) / "bad_kind.json"
                    bad_path.write_text(json.dumps(bad_payload, ensure_ascii=False), encoding="utf-8")
                    with self.assertRaises(ValueError) as ctx:
                        PlanSession(data_path=bad_path)
                    self.assertIn("保留给时间轴内部，不能作为占用类别", str(ctx.exception))

            # JSON 的 continuous 只接受真正布尔值；字符串 "false" 不能被 bool() 误转成 True。
            for bad_continuous in ("false", "true", 0, 1, None):
                with self.subTest(json_continuous=bad_continuous):
                    bad_payload = {
                        "now": "Mon 08:00",
                        "tasks": [{
                            "id": "t", "title": "任务", "duration": 30,
                            "deadline": "Mon 10:00", "continuous": bad_continuous,
                        }],
                        "busy": [],
                    }
                    bad_path = Path(tmp) / "bad_continuous.json"
                    bad_path.write_text(json.dumps(bad_payload, ensure_ascii=False), encoding="utf-8")
                    with self.assertRaises(TypeError):
                        PlanSession(data_path=bad_path)


if __name__ == "__main__":
    unittest.main()
