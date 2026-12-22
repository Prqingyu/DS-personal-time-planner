"""个人时间规划与动态重排 · 双向链表时间轴（课程第 2 章「线性表」的实战）。

把 [0, horizon_end) 的每个时段串联成一条**真正的双向链表**：

    head ⇄ 段 1 ⇄ 段 2 ⇄ … ⇄ tail

每个结点保存 ``[start, end)``、种类 ``kind`` 与引用 ``ref``（忙块 id / 任务 id）。
初始化时用忙块把一周铺满，其余为 ``free``；``split_at`` 在槽边界切段，
``mark`` 可以覆盖任意区间并把相邻同 (kind, ref) 的段合并。
空闲查询只看 ``kind == "free"`` 的段，区间一律左闭右开。

链表操作（切分、覆盖、合并）都是 O(段数) 的线性扫描；一周最多 672 槽，
段数很少，这样的实现换来了直观、可检查的 ``prev/next`` 指针。
"""

from __future__ import annotations

from typing import Iterator

from .models import Busy, WEEK_SLOTS


class Node:
    """双向链表结点；``prev/next`` 都是 Node 或 None（首尾是哨兵结点）。"""

    __slots__ = ("start", "end", "kind", "ref", "prev", "next")

    def __init__(
        self,
        start: int,
        end: int,
        kind: str,
        ref: str | None = None,
        prev: "Node | None" = None,
        next: "Node | None" = None,
    ) -> None:
        self.start = start
        self.end = end
        self.kind = kind
        self.ref = ref
        self.prev = prev
        self.next = next

    @property
    def length(self) -> int:
        return max(0, self.end - self.start)

    def __repr__(self) -> str:  # 不展开 prev/next，避免调试输出无穷递归
        return f"Node([{self.start}, {self.end}), {self.kind!r}, ref={self.ref!r})"


class Timeline:
    """用双向链表维护的时间轴。

    ``head`` / ``tail`` 是哨兵结点（不参与迭代与覆盖），这样插入/删除首尾段
    时不必特判空表；常用查询都从实际结点（``head.next`` 到 ``tail``）遍历。
    """

    def __init__(self, busy: list[Busy], horizon_end: int = WEEK_SLOTS) -> None:
        if not isinstance(horizon_end, int) or isinstance(horizon_end, bool) or horizon_end <= 0:
            raise ValueError("horizon_end 必须是正整数槽")
        self.horizon_end = horizon_end

        self.head = Node(-1, -1, "head")      # 头哨兵
        self.tail = Node(-1, -1, "tail")      # 尾哨兵
        self.head.next = self.tail
        self.tail.prev = self.head

        # 先铺一个整周空闲段，再用忙块覆盖；mark 会自动合并相邻同类段。
        self._insert_after(self.head, Node(0, horizon_end, "free", None))

        blocks = list(busy or [])
        validated = []
        for block in blocks:
            if not isinstance(block, Busy):
                raise TypeError("Timeline 的 busy 参数必须是 Busy 列表")
            if not (0 <= block.start < block.end <= horizon_end):
                raise ValueError(
                    f"忙块「{block.title}」 [{block.start}, {block.end}) 超出一周范围 [0, {horizon_end})"
                )
            validated.append(block)
        validated.sort(key=lambda b: (b.start, b.end))
        for earlier, later in zip(validated, validated[1:]):
            if later.start < earlier.end:
                raise ValueError(
                    f"忙块重叠：「{earlier.title}」[{earlier.start}, {earlier.end}) 与 "
                    f"「{later.title}」[{later.start}, {later.end})"
                )
        for block in validated:
            self.mark(block.start, block.end, block.kind, block.id)

    # ------------------------------------------------------------------
    # 链表基本操作
    # ------------------------------------------------------------------
    def _insert_after(self, prev: Node, node: Node) -> None:
        """把 node 插到 prev 后面（O(1)）。"""
        after = prev.next
        node.prev = prev
        node.next = after
        prev.next = node
        after.prev = node  # type: ignore[union-attr]

    def _unlink(self, node: Node) -> None:
        """从链表中摘除 node（O(1)），并断开它的 prev/next 防止悬挂引用。"""
        before, after = node.prev, node.next
        if before is not None:
            before.next = after
        if after is not None:
            after.prev = before
        node.prev = None
        node.next = None

    def iter_nodes(self) -> Iterator[Node]:
        """按时间顺序迭代所有实际段（不含首尾哨兵）。"""
        node = self.head.next
        while node is not None and node is not self.tail:
            yield node
            node = node.next

    def node_at(self, slot: int) -> Node:
        """返回包含 slot 的段（0 <= slot < horizon_end）。"""
        if not isinstance(slot, int) or isinstance(slot, bool):
            raise TypeError("slot 必须是整数槽")
        if not (0 <= slot < self.horizon_end):
            raise IndexError(f"槽 {slot} 超出一周范围 [0, {self.horizon_end})")
        node = self.head.next
        while node is not None and node is not self.tail:
            if node.start <= slot < node.end:
                return node
            if node.start > slot:
                break
            node = node.next
        raise RuntimeError(f"时间轴在槽 {slot} 处出现缺口，链表已损坏")

    def split_at(self, slot: int) -> None:
        """在 slot 边界切段；若 slot 恰好落在某个结点边界上则什么也不做。

        切分只是在边界处新增一个结点，两段只是“暂时同类”，mark 之后会合并。
        """
        if not isinstance(slot, int) or isinstance(slot, bool):
            raise TypeError("slot 必须是整数槽")
        if slot <= 0 or slot >= self.horizon_end:
            return
        node = self.node_at(slot)
        if slot == node.start:
            return
        # node.start < slot < node.end，拆成 [node.start, slot) 与 [slot, node.end)
        right = Node(slot, node.end, node.kind, node.ref)
        node.end = slot
        after = node.next
        node.next = right
        right.prev = node
        right.next = after
        if after is not None:
            after.prev = right

    def mark(self, start: int, end: int, kind: str, ref: str | None = None) -> None:
        """把 [start, end) 覆盖为 (kind, ref)，并合并左右相邻同类段。

        覆盖可能跨多个已有段（如把空闲块切出一段标为任务）；被完全吞掉的
        结点会摘链。复杂度 O(段数)。
        """
        if not isinstance(kind, str) or not kind:
            raise ValueError("kind 必须是非空字符串")
        if not isinstance(start, int) or not isinstance(end, int):
            raise TypeError("start/end 必须是整数槽")
        if not (0 <= start < end <= self.horizon_end):
            raise ValueError(f"mark 区间 [{start}, {end}) 超出 [0, {self.horizon_end})")

        self.split_at(start)
        self.split_at(end)

        first = self.node_at(start)
        before = first.prev
        removed: list[Node] = []
        node = first
        while node is not None and node is not self.tail and node.start < end:
            following = node.next
            removed.append(node)
            node = following
        after = node if node is not None else self.tail

        new_node = Node(start, end, kind, ref)
        new_node.prev = before
        new_node.next = after
        if before is not None:
            before.next = new_node
        if after is not None:
            after.prev = new_node
        for old in removed:
            old.prev = None
            old.next = None

        # 先与左邻合并：左邻吞掉新段。
        if (
            before is not None
            and before is not self.head
            and (before.kind, before.ref) == (new_node.kind, new_node.ref)
        ):
            before.end = new_node.end
            before.next = after
            if after is not None:
                after.prev = before
            new_node = before

        # 再与右邻合并：当前段吞掉右邻。
        right = new_node.next
        if (
            right is not None
            and right is not self.tail
            and (right.kind, right.ref) == (new_node.kind, new_node.ref)
        ):
            new_node.end = right.end
            new_node.next = right.next
            if right.next is not None:
                right.next.prev = new_node
            right.prev = None
            right.next = None

    # ------------------------------------------------------------------
    # 空闲查询（只看 kind == "free"，区间左闭右开）
    # ------------------------------------------------------------------
    def free_segments(self, start: int, end: int) -> list[tuple[int, int]]:
        """[start, end) 内所有连续空闲段（自动合并被 split_at 切开的同类段）。"""
        lo = max(0, int(start))
        hi = min(self.horizon_end, int(end))
        if lo >= hi:
            return []
        result: list[tuple[int, int]] = []
        for node in self.iter_nodes():
            if node.end <= lo:
                continue
            if node.start >= hi:
                break
            if node.kind != "free":
                continue
            a, b = max(lo, node.start), min(hi, node.end)
            if a >= b:
                continue
            if result and result[-1][1] == a:
                # split_at 之后可能留下相邻的空闲结点；在查询口径上它们是一整段。
                result[-1] = (result[-1][0], b)
            else:
                result.append((a, b))
        return result

    def free_slots(self, start: int, end: int) -> int:
        """[start, end) 内的空闲槽数。"""
        return sum(b - a for a, b in self.free_segments(start, end))

    def largest_free_block(self, start: int, end: int) -> tuple[int, int] | None:
        """[start, end) 内最长的连续空闲段（并列取最早的一段）；没有则 None。"""
        best: tuple[int, int] | None = None
        for seg in self.free_segments(start, end):
            if best is None or (seg[1] - seg[0]) > (best[1] - best[0]):
                best = seg
        return best

    def task_blocks(self) -> list[tuple[str, int, int]]:
        """所有 kind == "task" 的段：(任务 id, start, end)，按时间顺序。"""
        return [
            (node.ref, node.start, node.end)
            for node in self.iter_nodes()
            if node.kind == "task"
        ]

    # ------------------------------------------------------------------
    # 自检
    # ------------------------------------------------------------------
    def validate(self) -> list[str]:
        """结构自检：覆盖连续、无零长、无重叠、首尾哨兵与双向指针一致。

        返回错误信息列表；空列表表示时间轴合法。
        """
        errors: list[str] = []
        head, tail = self.head, self.tail
        if head is None or tail is None:
            return ["缺少首尾哨兵"]
        if head.prev is not None:
            errors.append("头哨兵 prev 应为 None")
        if tail.next is not None:
            errors.append("尾哨兵 next 应为 None")
        if head.next is None:
            errors.append("头哨兵的 next 为空")
            return errors

        seen: set[int] = set()
        prev = head
        node = head.next
        expected = 0
        steps = 0
        max_steps = self.horizon_end + 5  # 正常情况下结点数远小于槽数
        while node is not tail:
            steps += 1
            if node is None:
                errors.append("next 指针意外为空（断链）")
                break
            if steps > max_steps or id(node) in seen:
                errors.append("链表出现环或结点数异常")
                break
            seen.add(id(node))
            if node.prev is not prev:
                errors.append(f"槽 {expected} 处 prev 指针不一致")
            if prev.next is not node:
                errors.append(f"槽 {expected} 处 next 指针不一致")
            if not isinstance(node.start, int) or not isinstance(node.end, int):
                errors.append("结点 start/end 不是整数")
            else:
                if node.end <= node.start:
                    errors.append(f"结点 [{node.start}, {node.end}) 为零长或负长")
                if node.start != expected:
                    errors.append(
                        f"覆盖不连续：期望从 {expected} 开始，实际 {node.start}"
                    )
                if node.end > self.horizon_end:
                    errors.append(f"结点终点 {node.end} 超出 horizon_end")
                expected = node.end
            prev = node
            node = node.next

        if node is tail:
            if tail.prev is not prev:
                errors.append("尾哨兵 prev 未指向最后一个结点")
            if prev.next is not tail:
                errors.append("最后一个结点的 next 未指向尾哨兵")
            if expected != self.horizon_end:
                errors.append(
                    f"覆盖未到达终点：expected={expected}, horizon_end={self.horizon_end}"
                )
        return errors


__all__ = ["Node", "Timeline"]
