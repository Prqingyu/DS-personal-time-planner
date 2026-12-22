"""依赖图 DependencyGraph：链、菱形、环、自环、下游。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.graph import DependencyGraph  # noqa: E402


class DependencyGraphTests(unittest.TestCase):
    def test_chain(self):
        nodes = ["A", "B", "C", "D"]
        edges = [("A", "B"), ("B", "C"), ("C", "D")]
        graph = DependencyGraph(nodes, edges)
        order, cycles = graph.kahn()
        self.assertEqual(order, ["A", "B", "C", "D"])
        self.assertEqual(cycles, [])
        self.assertTrue(graph.topological_check(order))
        self.assertFalse(graph.topological_check([]))
        self.assertFalse(graph.topological_check(["A", "B", "C"]))
        self.assertFalse(graph.topological_check(["A", "A", "B", "C", "D"]))
        self.assertEqual(graph.indegree, {"A": 0, "B": 1, "C": 1, "D": 1})

    def test_diamond(self):
        nodes = ["A", "B", "C", "D", "E"]
        edges = [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D"), ("D", "E")]
        graph = DependencyGraph(nodes, edges)
        order, cycles = graph.kahn()
        self.assertEqual(len(order), len(nodes))
        self.assertEqual(cycles, [])
        self.assertEqual(set(order), set(nodes))
        self.assertEqual(order[0], "A")
        self.assertEqual(order[-1], "E")
        position = {name: i for i, name in enumerate(order)}
        for u, v in edges:
            self.assertLess(position[u], position[v])
        self.assertTrue(graph.topological_check(order))
        self.assertFalse(graph.topological_check(["B", "A", "C", "D", "E"]))

    def test_two_cycles_and_downstream(self):
        # s→A↔B→C（环 A,B 及下游 C）；D→E→F→D（环 D,E,F），E→t。
        nodes = ["s", "A", "B", "C", "D", "E", "F", "z", "t"]
        edges = [
            ("s", "A"),
            ("A", "B"),
            ("B", "A"),
            ("B", "C"),
            ("D", "E"),
            ("E", "F"),
            ("F", "D"),
            ("E", "t"),
        ]
        graph = DependencyGraph(nodes, edges)
        order, cycles = graph.kahn()
        self.assertEqual(order, ["s", "z"])
        # 有环图不存在覆盖全部结点的拓扑序；残缺前缀不算。
        self.assertFalse(graph.topological_check(order))
        # 环结点恰为 A,B,D,E,F；下游 C、t 不能被误算进“环上结点”。
        self.assertEqual(cycles, ["A", "B", "D", "E", "F"])
        self.assertTrue(set(cycles) <= set(nodes))
        self.assertNotIn("C", cycles)
        self.assertNotIn("t", cycles)
        self.assertEqual(graph.descendants(["A", "D"]), ["B", "C", "E", "F", "t"])
        self.assertEqual(graph.descendants(["C"]), [])
        # kahn 可重复调用，入度不被上次调用污染。
        self.assertEqual(graph.kahn(), (order, cycles))
        self.assertEqual(graph.indegree["A"], 2)

    def test_all_nodes_in_one_cycle_sorted_by_id(self):
        nodes = ["C", "A", "B"]
        edges = [("A", "B"), ("B", "C"), ("C", "A")]
        graph = DependencyGraph(nodes, edges)
        order, cycles = graph.kahn()
        self.assertEqual(order, [])
        self.assertEqual(cycles, ["A", "B", "C"])

    def test_self_loop(self):
        nodes = ["S", "A", "B"]
        edges = [("S", "B"), ("A", "A"), ("A", "B")]
        graph = DependencyGraph(nodes, edges)
        order, cycles = graph.kahn()
        self.assertEqual(order, ["S"])
        self.assertEqual(cycles, ["A"])
        self.assertEqual(graph.descendants(["A"]), ["B"])
        self.assertFalse(graph.topological_check(order))

    def test_isolated_nodes_and_duplicate_edges(self):
        graph = DependencyGraph(["B", "A", "C"], [("A", "B"), ("A", "B")])
        order, cycles = graph.kahn()
        self.assertEqual(cycles, [])
        self.assertEqual(order, ["A", "C", "B"])  # nodes 顺序：A,C 先入队
        self.assertTrue(graph.topological_check(order))
        self.assertEqual(graph.indegree["B"], 2)  # 重边按输入计两次（不影响拓扑合法性）

    def test_invalid_edges_are_rejected(self):
        with self.assertRaises(ValueError):
            DependencyGraph(["A"], [("A", "ghost")])
        with self.assertRaises(ValueError):
            DependencyGraph(["A"], [("ghost", "A")])
        with self.assertRaises(ValueError):
            DependencyGraph(["A"], [("A",)])
        # 重复 node 名字去重并保留顺序
        graph = DependencyGraph(["A", "A", "B"], [("A", "B")])
        self.assertEqual(graph.nodes, ["A", "B"])
        self.assertEqual(graph.kahn(), (["A", "B"], []))


if __name__ == "__main__":
    unittest.main()
