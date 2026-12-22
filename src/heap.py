"""个人时间规划与动态重排 · 索引二叉最小堆（课程第 9 章「堆排序」的堆结构应用）。

数组二叉堆 + ``item -> 数组下标`` 位置表：

* 下标 i 的左右孩子是 2i+1、2i+2，父亲是 (i-1)//2；
* 比较的是 ``(key, item)``，其中 key 是元组（Python 元组按字典序比较），
  item 只在 key 完全相同时充当稳定的决胜项；
* ``push / pop / update / remove`` 都是 O(log n)，``peek`` O(1)，
  ``entries`` 按数组顺序返回，界面可直接画完全二叉树。

调度器在空档或水位变化后用 ``update`` 原地刷新任务键，用 ``remove`` 剔除
已判 late 的任务，而不必重建整个堆。
"""

from __future__ import annotations

from typing import Any


class IndexedMinHeap:
    """带位置索引的数组二叉最小堆。"""

    def __init__(self) -> None:
        # 每个元素存成 (key, item)；key 约定为 tuple，item 为任务 id 字符串。
        self._heap: list[tuple[Any, str]] = []
        self._pos: dict[str, int] = {}

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._heap)

    def __contains__(self, item: str) -> bool:
        return item in self._pos

    def peek(self) -> tuple[tuple, str] | None:
        """查看堆顶 (key, item)；空堆返回 None。"""
        if not self._heap:
            return None
        return self._heap[0]

    def entries(self) -> list[tuple[tuple, str]]:
        """按**数组顺序**返回全部 (key, item)，供界面画完全二叉树。"""
        return list(self._heap)

    def entries_with_index(self) -> list[tuple[int, tuple, str]]:
        """扩展辅助：返回 (下标, key, item)，方便界面画数组/标父亲孩子。"""
        return [(i, key, item) for i, (key, item) in enumerate(self._heap)]

    # ------------------------------------------------------------------
    # 修改
    # ------------------------------------------------------------------
    def push(self, item: str, key: tuple) -> None:
        """插入新元素；若 item 已存在则抛 ValueError（更新请用 update）。"""
        if item in self._pos:
            raise ValueError(f"元素 {item!r} 已在堆中，更新键请用 update()")
        self._heap.append((key, item))
        index = len(self._heap) - 1
        self._pos[item] = index
        self._sift_up(index)

    def pop(self) -> tuple[tuple, str] | None:
        """弹出并返回堆顶 (key, item)；空堆返回 None。"""
        if not self._heap:
            return None
        top = self._heap[0]
        last = self._heap.pop()
        del self._pos[top[1]]
        if self._heap:
            self._heap[0] = last
            self._pos[last[1]] = 0
            self._sift_down(0)
        return top

    def update(self, item: str, key: tuple) -> None:
        """把 item 的 key 改成 key，并同时向上、向下修复堆性质。"""
        if item not in self._pos:
            raise KeyError(f"元素 {item!r} 不在堆中")
        index = self._pos[item]
        self._heap[index] = (key, item)
        self._sift_up(index)
        self._sift_down(self._pos[item])

    def remove(self, item: str) -> None:
        """删除任意元素（把末尾元素换到它的位置后修复堆）。"""
        if item not in self._pos:
            raise KeyError(f"元素 {item!r} 不在堆中")
        index = self._pos[item]
        last_index = len(self._heap) - 1
        if index != last_index:
            self._swap(index, last_index)
        self._heap.pop()
        del self._pos[item]
        if index < len(self._heap):
            self._sift_up(index)
            self._sift_down(index)

    # ------------------------------------------------------------------
    # 堆调整
    # ------------------------------------------------------------------
    def _swap(self, i: int, j: int) -> None:
        heap = self._heap
        heap[i], heap[j] = heap[j], heap[i]
        self._pos[heap[i][1]] = i
        self._pos[heap[j][1]] = j

    def _sift_up(self, index: int) -> None:
        heap = self._heap
        while index > 0:
            parent = (index - 1) // 2
            if not (heap[index] < heap[parent]):
                break
            self._swap(index, parent)
            index = parent

    def _sift_down(self, index: int) -> None:
        heap = self._heap
        n = len(heap)
        while True:
            left = 2 * index + 1
            if left >= n:
                break
            right = left + 1
            smallest = left
            if right < n and heap[right] < heap[left]:
                smallest = right
            if not (heap[smallest] < heap[index]):
                break
            self._swap(index, smallest)
            index = smallest


__all__ = ["IndexedMinHeap"]
