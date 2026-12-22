"""索引二叉堆 IndexedMinHeap 测试（含 300 组随机操作对照 sorted）。"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.heap import IndexedMinHeap  # noqa: E402


class IndexedMinHeapBasicTests(unittest.TestCase):
    def test_empty_heap(self):
        heap = IndexedMinHeap()
        self.assertEqual(len(heap), 0)
        self.assertIsNone(heap.peek())
        self.assertIsNone(heap.pop())
        self.assertEqual(heap.entries(), [])
        self.assertNotIn("a", heap)

    def test_push_pop_is_lexicographic_by_key_then_item(self):
        heap = IndexedMinHeap()
        heap.push("a", (3, "x"))
        heap.push("b", (1, "z"))
        heap.push("c", (1, "a"))
        heap.push("d", (2, -1, "d"))
        self.assertEqual(len(heap), 4)
        self.assertIn("a", heap)
        self.assertEqual(heap.peek(), ((1, "a"), "c"))
        self.assertEqual(heap.pop(), ((1, "a"), "c"))
        self.assertEqual(heap.pop(), ((1, "z"), "b"))
        self.assertEqual(heap.pop(), ((2, -1, "d"), "d"))
        self.assertEqual(heap.pop(), ((3, "x"), "a"))
        self.assertIsNone(heap.pop())
        self.assertEqual(len(heap), 0)
        self.assertNotIn("a", heap)

    def test_entries_is_array_order_not_sorted_order(self):
        heap = IndexedMinHeap()
        for item, key in [("a", (4,)), ("b", (2,)), ("c", (5,)), ("d", (1,)), ("e", (3,))]:
            heap.push(item, key)
        entries = heap.entries()
        self.assertEqual(entries[0], ((1,), "d"))
        self.assertEqual(len(entries), 5)
        self.assertEqual({item for _, item in entries}, {"a", "b", "c", "d", "e"})
        for i in range(1, len(entries)):
            parent = (i - 1) // 2
            self.assertLessEqual(entries[parent], entries[i])
        self.assertEqual(entries, heap.entries())
        self.assertEqual([(k, it) for k, it in sorted(entries)], [((1,), "d"), ((2,), "b"), ((3,), "e"), ((4,), "a"), ((5,), "c")])

    def test_update_moves_both_directions(self):
        heap = IndexedMinHeap()
        heap.push("a", (5,))
        heap.push("b", (3,))
        heap.push("c", (9,))
        heap.push("d", (1,))
        self.assertEqual(heap.peek(), ((1,), "d"))

        # 增大堆顶：向下筛。
        heap.update("d", (20,))
        self.assertEqual(heap.peek(), ((3,), "b"))
        # 减小末尾：向上筛。
        heap.update("c", (0,))
        self.assertEqual(heap.peek(), ((0,), "c"))
        # 相同 key 再 update 不应破坏结构。
        heap.update("c", (0,))
        self.assertEqual(heap.peek(), ((0,), "c"))
        # 中间元素增大/减小。
        heap.update("a", (2,))
        self.assertEqual(heap.peek(), ((0,), "c"))
        self.assertEqual([item for _, item in [heap.pop(), heap.pop(), heap.pop(), heap.pop()]], ["c", "a", "b", "d"])

    def test_remove_arbitrary_positions(self):
        heap = IndexedMinHeap()
        for i, key in enumerate([(4,), (1,), (7,), (2,), (9,), (3,)]):
            heap.push(f"i{i}", key)
        heap.remove("i4")  # 末尾、最大值
        self.assertNotIn("i4", heap)
        heap.remove("i0")  # 中间
        self.assertNotIn("i0", heap)
        heap.remove("i1")  # 堆顶
        self.assertEqual(len(heap), 3)
        heap.remove("i2")
        heap.remove("i3")
        heap.remove("i5")
        self.assertEqual(len(heap), 0)
        self.assertIsNone(heap.pop())
        with self.assertRaises(KeyError):
            heap.remove("i0")
        with self.assertRaises(KeyError):
            heap.update("i0", (1,))

    def test_push_duplicate_and_missing_operations(self):
        heap = IndexedMinHeap()
        heap.push("a", (1,))
        with self.assertRaises(ValueError):
            heap.push("a", (0,))
        with self.assertRaises(KeyError):
            heap.update("missing", (1,))
        with self.assertRaises(KeyError):
            heap.remove("missing")
        self.assertEqual(len(heap), 1)
        self.assertEqual(heap.peek(), ((1,), "a"))


class IndexedMinHeapRandomTests(unittest.TestCase):
    def _reference_min(self, ref: dict[str, tuple]) -> tuple[tuple, str] | None:
        if not ref:
            return None
        item = min(ref, key=lambda name: (ref[name], name))
        return (ref[item], item)

    def _check(self, heap: IndexedMinHeap, ref: dict[str, tuple], group: int, step: int) -> None:
        expected_peek = self._reference_min(ref)
        self.assertEqual(heap.peek(), expected_peek, f"group {group} step {step}: peek")
        self.assertEqual(len(heap), len(ref), f"group {group} step {step}: len")
        for name in ref:
            self.assertIn(name, heap, f"group {group} step {step}: contains")
        entries = heap.entries()
        self.assertEqual(len(entries), len(ref), f"group {group} step {step}: entries len")
        self.assertEqual({item for _, item in entries}, set(ref), f"group {group} step {step}: entries items")
        for key, item in entries:
            self.assertEqual(ref[item], key, f"group {group} step {step}: key mismatch")
        for i in range(1, len(entries)):
            parent = (i - 1) // 2
            self.assertLessEqual(
                (entries[parent][0], entries[parent][1]),
                (entries[i][0], entries[i][1]),
                f"group {group} step {step}: 堆序被破坏 i={i}",
            )
        expected_sorted = sorted(((ref[item], item) for item in ref), key=lambda pair: (pair[0], pair[1]))
        self.assertEqual(sorted(entries, key=lambda pair: (pair[0], pair[1])), expected_sorted)
        self.assertIs(type(entries), list)

    def test_random_300_groups_against_sorted_reference(self):
        groups = 300
        for group in range(groups):
            rng = random.Random(880000 + group)
            heap = IndexedMinHeap()
            ref: dict[str, tuple] = {}
            next_id = 0
            for step in range(rng.randint(30, 55)):
                op = rng.choices(
                    ["push", "update", "remove", "pop", "peek"],
                    weights=[5, 3, 2, 2, 1],
                )[0]
                if op in ("update", "remove") and not ref:
                    op = "push"
                if op == "push":
                    item = f"item-{next_id}"
                    next_id += 1
                    key = (rng.randint(0, 7), rng.choice("abc"))
                    heap.push(item, key)
                    ref[item] = key
                elif op == "update":
                    item = rng.choice(list(ref))
                    key = (rng.randint(0, 7), rng.choice("abc"))
                    heap.update(item, key)
                    ref[item] = key
                elif op == "remove":
                    item = rng.choice(list(ref))
                    heap.remove(item)
                    del ref[item]
                elif op == "pop":
                    expected = self._reference_min(ref)
                    self.assertEqual(heap.pop(), expected, f"group {group} step {step}: pop")
                    if expected is not None:
                        del ref[expected[1]]
                else:
                    self.assertEqual(heap.peek(), self._reference_min(ref))
                self._check(heap, ref, group, step)
            # 收尾：全部 pop 出来必须与排序顺序一致。
            expected_order = sorted(((key, item) for item, key in ref.items()), key=lambda pair: (pair[0], pair[1]))
            actual_order = [heap.pop() for _ in range(len(ref))]
            self.assertEqual(actual_order, expected_order, f"group {group}: 全部 pop")
            self.assertEqual(len(heap), 0)
        self.assertEqual(groups, 300)


if __name__ == "__main__":
    unittest.main()
