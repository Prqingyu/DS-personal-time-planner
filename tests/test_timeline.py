"""双向链表 Timeline 的性质测试（含 500 次随机 mark）。"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import Busy  # noqa: E402
from src.timeline import Node, Timeline  # noqa: E402
from tests.support import make_random_busy  # noqa: E402


def node_records(timeline: Timeline) -> list[tuple[int, int, str, str | None]]:
    return [(n.start, n.end, n.kind, n.ref) for n in timeline.iter_nodes()]


class TimelineInitTests(unittest.TestCase):
    def test_init_fills_whole_week_and_marks_busy(self):
        busy = [
            Busy("b1", "数据结构", 10, 20, "class"),
            Busy("b2", "临时会议", 20, 30, "meeting"),
            Busy("b3", "休息", 0, 7, "rest"),
        ]
        timeline = Timeline(busy, 672)
        self.assertEqual(timeline.horizon_end, 672)
        self.assertEqual(
            node_records(timeline),
            [
                (0, 7, "rest", "b3"),
                (7, 10, "free", None),
                (10, 20, "class", "b1"),
                (20, 30, "meeting", "b2"),
                (30, 672, "free", None),
            ],
        )
        self.assertEqual(timeline.validate(), [])

        nodes = list(timeline.iter_nodes())
        self.assertIs(timeline.head.next, nodes[0])
        self.assertIs(timeline.tail.prev, nodes[-1])
        self.assertIsNone(timeline.head.prev)
        self.assertIsNone(timeline.tail.next)
        self.assertIsInstance(nodes[0], Node)
        for left, right in zip(nodes, nodes[1:]):
            self.assertIs(left.next, right)
            self.assertIs(right.prev, left)

        self.assertEqual(timeline.node_at(0).kind, "rest")
        self.assertEqual(timeline.node_at(6).kind, "rest")
        self.assertEqual(timeline.node_at(7).kind, "free")
        self.assertEqual(timeline.node_at(10).kind, "class")
        self.assertEqual(timeline.node_at(19).kind, "class")
        self.assertEqual(timeline.node_at(20).kind, "meeting")
        self.assertEqual(timeline.node_at(29).kind, "meeting")
        self.assertEqual(timeline.node_at(30).kind, "free")
        self.assertEqual(timeline.node_at(671).end, 672)
        for bad in (-1, 672, 999):
            with self.subTest(bad=bad):
                with self.assertRaises(IndexError):
                    timeline.node_at(bad)

        self.assertEqual(timeline.free_segments(0, 672), [(7, 10), (30, 672)])
        self.assertEqual(timeline.free_segments(5, 35), [(7, 10), (30, 35)])
        self.assertEqual(timeline.free_segments(20, 25), [])
        self.assertEqual(timeline.free_segments(30, 30), [])
        self.assertEqual(timeline.free_slots(0, 672), 3 + 642)
        self.assertEqual(timeline.free_slots(8, 32), 2 + 2)
        self.assertEqual(timeline.largest_free_block(0, 35), (30, 35))
        self.assertEqual(timeline.largest_free_block(7, 10), (7, 10))
        self.assertIsNone(timeline.largest_free_block(10, 30))
        self.assertEqual(timeline.task_blocks(), [])

    def test_init_empty_and_busy_validation(self):
        timeline = Timeline([], 672)
        self.assertEqual(node_records(timeline), [(0, 672, "free", None)])
        self.assertEqual(timeline.validate(), [])
        self.assertEqual(timeline.free_slots(0, 672), 672)
        self.assertEqual(timeline.largest_free_block(0, 672), (0, 672))

        # 忙块相邻但不同 kind 不合并，各自保留。
        timeline2 = Timeline(
            [Busy("a", "课", 0, 5, "class"), Busy("b", "课2", 5, 10, "class")], 20
        )
        self.assertEqual(
            node_records(timeline2),
            [(0, 5, "class", "a"), (5, 10, "class", "b"), (10, 20, "free", None)],
        )

        with self.assertRaises(ValueError):
            Timeline([Busy("a", "x", 10, 20, "class"), Busy("b", "y", 15, 25, "rest")], 100)
        with self.assertRaises(ValueError):
            Timeline([Busy("a", "x", 10, 20, "class")], 15)
        with self.assertRaises(ValueError):
            Timeline([], 0)
        with self.assertRaises(TypeError):
            Timeline(["not busy"], 100)

    def test_free_queries_merge_split_free_nodes(self):
        timeline = Timeline([], 100)
        timeline.split_at(30)
        timeline.split_at(60)
        self.assertEqual(node_records(timeline), [(0, 30, "free", None), (30, 60, "free", None), (60, 100, "free", None)])
        self.assertEqual(timeline.validate(), [])  # split 造成的同类相邻不算结构错误
        # 查询口径上，被 split_at 切开的相邻空闲结点是一整段。
        self.assertEqual(timeline.free_segments(0, 100), [(0, 100)])
        self.assertEqual(timeline.largest_free_block(0, 100), (0, 100))
        self.assertEqual(timeline.free_slots(0, 100), 100)


class TimelineSplitMarkTests(unittest.TestCase):
    def test_split_at_boundaries_and_mid(self):
        timeline = Timeline([], 672)
        original = timeline.node_at(0)
        timeline.split_at(0)
        timeline.split_at(672)
        timeline.split_at(100)
        self.assertEqual(node_records(timeline), [(0, 100, "free", None), (100, 672, "free", None)])
        self.assertEqual(timeline.validate(), [])
        nodes = list(timeline.iter_nodes())
        self.assertIs(nodes[0], original)
        self.assertEqual(nodes[0].end, 100)
        self.assertIs(nodes[0].next, nodes[1])
        self.assertIs(nodes[1].prev, nodes[0])
        self.assertIs(timeline.node_at(99), nodes[0])
        self.assertIs(timeline.node_at(100), nodes[1])
        # 已经在边界上：不再切分。
        timeline.split_at(100)
        self.assertEqual(len(list(timeline.iter_nodes())), 2)

    def test_mark_splits_covers_and_merges_neighbors(self):
        timeline = Timeline([], 672)
        timeline.mark(20, 30, "task", "A")
        self.assertEqual(
            node_records(timeline),
            [(0, 20, "free", None), (20, 30, "task", "A"), (30, 672, "free", None)],
        )
        self.assertEqual(timeline.task_blocks(), [("A", 20, 30)])
        self.assertEqual(timeline.validate(), [])

        # 右侧同类（task/A）合并 → [20,40)
        timeline.mark(30, 40, "task", "A")
        self.assertEqual(
            node_records(timeline),
            [(0, 20, "free", None), (20, 40, "task", "A"), (40, 672, "free", None)],
        )
        self.assertEqual(timeline.task_blocks(), [("A", 20, 40)])

        # 覆盖 [10,50) 的部分旧任务/空闲，产生一个 B 段。
        timeline.mark(10, 50, "task", "B")
        self.assertEqual(
            node_records(timeline),
            [(0, 10, "free", None), (10, 50, "task", "B"), (50, 672, "free", None)],
        )
        self.assertEqual(timeline.task_blocks(), [("B", 10, 50)])

        # 标回 free：左右 free 都合并，回到一整段。
        timeline.mark(10, 50, "free")
        self.assertEqual(node_records(timeline), [(0, 672, "free", None)])
        self.assertEqual(timeline.validate(), [])

    def test_mark_merges_separated_same_ref_once_connected(self):
        timeline = Timeline([], 100)
        timeline.mark(10, 20, "class", "c1")
        timeline.mark(30, 40, "class", "c1")
        self.assertEqual(len(list(timeline.iter_nodes())), 5)
        # 填上中间的空洞，三段 c1 应合并成 [10,40)
        timeline.mark(20, 30, "class", "c1")
        self.assertEqual(
            node_records(timeline),
            [(0, 10, "free", None), (10, 40, "class", "c1"), (40, 100, "free", None)],
        )
        # 相邻但 ref 不同：不合并。
        timeline.mark(40, 50, "class", "c2")
        self.assertEqual(
            node_records(timeline),
            [
                (0, 10, "free", None),
                (10, 40, "class", "c1"),
                (40, 50, "class", "c2"),
                (50, 100, "free", None),
            ],
        )
        # 覆盖中间一段为不同 kind 时把 c1 切回两段。
        timeline.mark(20, 25, "meeting", "m1")
        self.assertEqual(
            node_records(timeline),
            [
                (0, 10, "free", None),
                (10, 20, "class", "c1"),
                (20, 25, "meeting", "m1"),
                (25, 40, "class", "c1"),
                (40, 50, "class", "c2"),
                (50, 100, "free", None),
            ],
        )
        self.assertEqual(timeline.validate(), [])

    def test_mark_invalid_ranges(self):
        timeline = Timeline([], 100)
        for start, end in [(0, 0), (5, 5), (-1, 10), (10, 101), (50, 40)]:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    timeline.mark(start, end, "task", "x")
        with self.assertRaises(ValueError):
            timeline.mark(0, 10, "")
        self.assertEqual(timeline.validate(), [])


class TimelineValidateTests(unittest.TestCase):
    def _fresh(self) -> Timeline:
        timeline = Timeline([Busy("b", "课", 10, 20, "class")], 100)
        return timeline

    def test_validate_detects_corruptions(self):
        def zero_length(tl: Timeline) -> None:
            tl.node_at(0).end = tl.node_at(0).start

        def gap_or_overlap(tl: Timeline) -> None:
            list(tl.iter_nodes())[0].end += 1

        def broken_prev(tl: Timeline) -> None:
            list(tl.iter_nodes())[1].prev = None

        def broken_next(tl: Timeline) -> None:
            list(tl.iter_nodes())[0].next = None

        def broken_tail_prev(tl: Timeline) -> None:
            tl.tail.prev = list(tl.iter_nodes())[0]

        def broken_head_prev(tl: Timeline) -> None:
            tl.head.prev = list(tl.iter_nodes())[0]

        def loop(tl: Timeline) -> None:
            nodes = list(tl.iter_nodes())
            nodes[-1].next = nodes[0]

        corruptions = [zero_length, gap_or_overlap, broken_prev, broken_next, broken_tail_prev, broken_head_prev, loop]
        for corrupt in corruptions:
            with self.subTest(corruption=corrupt.__name__):
                timeline = self._fresh()
                self.assertEqual(timeline.validate(), [])
                corrupt(timeline)
                self.assertNotEqual(timeline.validate(), [])


class TimelineRandomMarkTests(unittest.TestCase):
    def test_random_500_marks_keep_coverage_and_links(self):
        rng = random.Random(20261215)
        timeline = Timeline(make_random_busy(rng, n_blocks=8), 672)
        self.assertEqual(timeline.validate(), [])
        kinds = ("free", "task", "class", "meeting", "custom", "rest", "completed")
        steps = 500
        for step in range(steps):
            start = rng.randrange(0, 672)
            end = rng.randint(start + 1, 672)
            kind = rng.choice(kinds)
            ref = None if kind == "free" else f"ref-{rng.randrange(0, 6)}"
            timeline.mark(start, end, kind, ref)

            self.assertEqual(timeline.validate(), [], f"step {step}: validate 不为空")
            expected = 0
            previous = timeline.head
            node = timeline.head.next
            seen_nodes = []
            while node is not timeline.tail:
                self.assertIsNotNone(node, f"step {step}: 断链")
                self.assertIs(node.prev, previous, f"step {step}: prev 不一致")
                self.assertIs(previous.next, node, f"step {step}: next 不一致")
                self.assertGreater(node.end, node.start, f"step {step}: 零长/负长")
                self.assertEqual(node.start, expected, f"step {step}: 覆盖不连续")
                expected = node.end
                previous = node
                node = node.next
                seen_nodes.append(previous)
                if len(seen_nodes) > 700:
                    self.fail(f"step {step}: 结点数异常，可能成环")
            self.assertEqual(expected, 672, f"step {step}: 未覆盖到 672")
            self.assertIs(timeline.tail.prev, previous, f"step {step}: tail.prev 错误")

            free_by_nodes = sum(n.end - n.start for n in seen_nodes if n.kind == "free")
            self.assertEqual(timeline.free_slots(0, 672), free_by_nodes, f"step {step}: free_slots 不一致")
            segments = timeline.free_segments(0, 672)
            self.assertEqual(sum(b - a for a, b in segments), free_by_nodes)
            for (_, b), (a2, _) in zip(segments, segments[1:]):
                self.assertLess(b, a2, f"step {step}: free_segments 未合并相邻空闲段")

            if step % 10 == 0:
                a = rng.randrange(0, 672)
                b = rng.randrange(a, 673)
                brute = sum(
                    max(0, min(n.end, b) - max(n.start, a))
                    for n in seen_nodes
                    if n.kind == "free"
                )
                self.assertEqual(timeline.free_slots(a, b), brute, f"step {step}: 截断 free_slots")
                best = None
                for a2, b2 in timeline.free_segments(a, b):
                    if best is None or b2 - a2 > best[1] - best[0]:
                        best = (a2, b2)
                self.assertEqual(timeline.largest_free_block(a, b), best)

        self.assertEqual(timeline.validate(), [])


if __name__ == "__main__":
    unittest.main()
