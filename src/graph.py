"""个人时间规划与动态重排 · 依赖图：邻接表 + Kahn 拓扑排序 + 环识别（课程第 7 章「图」）。

边 ``(u, v)`` 表示“u 是 v 的前置任务”，即必须先完成 u 才能做 v。

* ``kahn()`` 用入度队列求拓扑序，复杂度 O(V+E)；
* Kahn 结束后“剩余入度 > 0”的结点既包含真正在环上的结点，也包含被环
  卡住的下游结点。为了能分别给出“循环依赖”和“前置任务无法排入”两种
  诊断，这里再用迭代 Kosaraju 强连通分量（O(V+E)）精确取出环上结点：
  SCC 大小 > 1 的结点必定在环上，单点 SCC 只有带自环时才算环。
* ``kahn()`` 的第二个返回值因此是**严格环上结点**（按 id 排序），不含下游；
  下游任务由调度器沿邻接表标成“前置任务无法排入”。

所有遍历都写成迭代式，避免 672 个任务时的递归深度风险。
"""

from __future__ import annotations

from collections import deque
from typing import Iterable


class DependencyGraph:
    """有向依赖图（邻接表 + 反邻接表）。"""

    def __init__(self, nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> None:
        # dict.fromkeys 去重并保留调用方给的顺序，保证拓扑序可复现。
        self.nodes: list[str] = list(dict.fromkeys(nodes))
        self.adj: dict[str, list[str]] = {node: [] for node in self.nodes}
        self.radj: dict[str, list[str]] = {node: [] for node in self.nodes}
        self.indegree: dict[str, int] = {node: 0 for node in self.nodes}

        for edge in edges:
            try:
                u, v = edge
            except (TypeError, ValueError) as exc:
                raise ValueError(f"边必须是 (u, v) 二元组：{edge!r}") from exc
            if u not in self.adj or v not in self.adj:
                raise ValueError(f"边 ({u!r}, {v!r}) 引用了不存在的结点")
            self.adj[u].append(v)
            self.radj[v].append(u)
            self.indegree[v] += 1

    def kahn(self) -> tuple[list[str], list[str]]:
        """返回 (拓扑序, 严格环上结点)。

        * 拓扑序包含所有能被 Kahn 弹出的结点（不含环及其下游）；
        * 第二个列表只含真正位于某个有向环上的结点，按 id 升序。
        """
        indeg = dict(self.indegree)
        queue: deque[str] = deque(
            node for node in self.nodes if indeg[node] == 0
        )
        order: list[str] = []
        while queue:
            u = queue.popleft()
            order.append(u)
            for v in self.adj[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    queue.append(v)

        return order, self.cycle_nodes()

    def cycle_nodes(self) -> list[str]:
        """所有位于有向环上的结点（SCC 大小 > 1，或自环），按 id 排序。"""
        cyclic: set[str] = set()
        for comp in self._sccs():
            if len(comp) > 1 or any(v == comp[0] for v in self.adj[comp[0]]):
                cyclic.update(comp)
        return sorted(cyclic)

    def descendants(self, starts: Iterable[str]) -> list[str]:
        """沿邻接边从 starts 出发能到达的**严格下游**结点（不含 starts 本身）。

        调度器用它把“环上/无法排入”任务的下游一并标成前置阻塞。
        """
        roots = set(starts)
        seen = set(roots)
        queue = deque(roots)
        reached: set[str] = set()
        while queue:
            u = queue.popleft()
            for v in self.adj.get(u, ()):
                reached.add(v)
                if v not in seen:
                    seen.add(v)
                    queue.append(v)
        reached -= roots
        return [node for node in self.nodes if node in reached]

    def topological_check(self, order: Iterable[str]) -> bool:
        """校验 order 是否是全图的一个拓扑序（每个结点恰出现一次，且满足所有边）。

        残缺列表（例如 [] 或只含无环前缀）不算拓扑序；有环图不存在这样的
        完整拓扑序，因此恒返回 False。供测试/自检用。
        """
        order = list(order)
        if len(order) != len(self.nodes) or set(order) != set(self.nodes):
            return False
        pos = {node: i for i, node in enumerate(order)}
        for u in self.nodes:
            for v in self.adj[u]:
                if u in pos and v in pos and pos[u] >= pos[v]:
                    return False
        return True

    # ------------------------------------------------------------------
    # 迭代 Kosaraju
    # ------------------------------------------------------------------
    def _sccs(self) -> list[list[str]]:
        """迭代式 Kosaraju：先按 DFS 完成顺序压栈，再在反图上收集 SCC。"""
        visited: set[str] = set()
        finish: list[str] = []
        for start in self.nodes:
            if start in visited:
                continue
            visited.add(start)
            stack: list[tuple[str, int]] = [(start, 0)]
            while stack:
                node, i = stack[-1]
                if i < len(self.adj[node]):
                    nxt = self.adj[node][i]
                    stack[-1] = (node, i + 1)
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append((nxt, 0))
                else:
                    finish.append(node)
                    stack.pop()

        assigned: set[str] = set()
        comps: list[list[str]] = []
        for start in reversed(finish):
            if start in assigned:
                continue
            assigned.add(start)
            comp: list[str] = []
            stack2 = [start]
            while stack2:
                node = stack2.pop()
                comp.append(node)
                for nxt in self.radj[node]:
                    if nxt not in assigned:
                        assigned.add(nxt)
                        stack2.append(nxt)
            comps.append(comp)
        return comps


__all__ = ["DependencyGraph"]
