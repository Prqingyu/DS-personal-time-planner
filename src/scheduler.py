"""个人时间规划与动态重排 · 调度器：链表时间轴 + 邻接表依赖 + 索引堆 + 贪心重排。

核心规则（DESIGN_SPEC 第 6 节）：

* ``deadline``（EDF）：按 ``(deadline, -importance, -difficulty, id)`` 升序；
* ``slack``（时间裕量优先）：``slack = 截止前剩余空闲槽 − remaining``，
  按 ``(slack, deadline, -importance, -difficulty, id)`` 升序；
* ``importance`` 是用户给任务标的重要度（1–5，默认 3）；它不越过主键，只在
  规则打平时排在同档候选的前面；
* 每到一个决策点（当前空档的当前位置 pos）都重算所有就绪任务的 slack 并刷新
  堆键，然后按优先级找第一个放得进当前空档的任务；堆顶放不下但以后仍有
  机会的跳过，已经不可能按时完成的标 ``late`` 并移出堆；
* 连续任务一次放完；可拆分任务放满当前空档（不越过 deadline）；
* 任务完成时解锁后继；每次 ``plan()`` 都从 ``self.busy`` 重新搭建时间轴、
  丢弃旧排块，因此 ``add_busy`` 后已完成（done）任务不动，其余重新排；
* ``now`` 之前的槽不安排；``deadline <= now`` 的任务直接 late。

这是贪心启发式（不是全局最优搜索），但它满足所有硬约束：
不越界、不与忙块重叠、不排到 deadline 之后、前置任务先于后继、
连续任务只落在一个块里。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .graph import DependencyGraph
from .heap import IndexedMinHeap
from .models import (
    MINUTES_PER_SLOT,
    WEEK_SLOTS,
    Busy,
    Decision,
    HeapEntry,
    PlanBlock,
    PlanResult,
    Task,
    TaskView,
    format_time,
    is_reserved_busy_kind,
    slot_to_label_cn,
)
from .rules import DEFAULT_RULE, RuleSpec, get_rule
from .timeline import Timeline

# 任务最终状态的集合（用于判断是否还能被修改/解锁）。
FINAL_STATUSES = frozenset({"done", "scheduled", "blocked", "late", "partial"})


@dataclass
class _State:
    """一次 plan() 内的可变任务状态（不写回 Task，保证 plan 可重复调用）。"""

    task: Task
    remaining: int
    placed: int = 0
    blocks: list[tuple[int, int]] = field(default_factory=list)
    status: str = "pending"
    reason: str = ""


# ----------------------------------------------------------------------
# 文本与环辅助
# ----------------------------------------------------------------------


def _hours_text(slots: int) -> str:
    """槽数 → “2”“1.5”“0.75” 这样的小时数字串。"""
    return f"{slots * MINUTES_PER_SLOT / 60:g}"


def _no_block_reason(remaining: int) -> str:
    return f"截止前没有连续 {_hours_text(remaining)} 小时空档"


def _slot_label(slot: int) -> str:
    """中文界面标签 ``"周一 14:00"``；超出一周范围的截止时间退化为绝对钟点。"""
    if 0 <= slot <= WEEK_SLOTS:
        return slot_to_label_cn(slot)
    return format_time(slot)


def _cycle_witness(
    adj: dict[str, list[str]], start: str, allowed: set[str]
) -> list[str]:
    """在 allowed（环上结点）内找一条经过 start 的最短有向环（BFS 回边）。"""
    if start in adj.get(start, ()):
        return [start, start]
    prev: dict[str, str] = {}
    queue: deque[str] = deque()
    for nxt in adj.get(start, ()):
        if nxt in allowed and nxt != start and nxt not in prev:
            prev[nxt] = start
            queue.append(nxt)
    while queue:
        node = queue.popleft()
        for nxt in adj.get(node, ()):
            if nxt == start:
                path = [node]
                while path[-1] != start:
                    path.append(prev[path[-1]])
                path.reverse()
                return path + [start]
            if nxt in allowed and nxt not in prev:
                prev[nxt] = node
                queue.append(nxt)
    return [start, start]  # 每个 cycle_nodes 中的点都应有环，这里只是兜底


def _shorten_cycle(path: list[str], max_nodes: int = 8) -> list[str]:
    """过长的环只保留首尾，避免 reason 变成一大段 id。"""
    if len(path) <= max_nodes:
        return path
    return path[: max_nodes - 2] + ["…", path[-1]]


def _continuous_can_finish(
    timeline: Timeline, start: int, deadline: int, remaining: int
) -> bool:
    """[start, deadline) 内是否存在长度 >= remaining 的整块空闲段。"""
    end = min(deadline, timeline.horizon_end)
    if end <= start:
        return False
    for seg_start, seg_end in timeline.free_segments(start, end):
        if seg_end - seg_start >= remaining:
            return True
    return False


# ----------------------------------------------------------------------


class Scheduler:
    """个人时间规划调度器。

    公开属性（核心契约；界面现在通过 session.SessionSnapshot 读取）：
      ``tasks: list[Task]``、``busy: list[Busy]``、``now: int``、``rule: str``。
    另有最近一次结果 ``last_result`` 与当时的时间轴 ``timeline``，供界面/测试
    检查（``timeline.validate() == []``），不参与调度状态。
    """

    def __init__(
        self,
        tasks: list[Task],
        busy: list[Busy],
        now: int = 56,
        rule: str = DEFAULT_RULE,
    ) -> None:
        self._rule_spec(rule)
        if not isinstance(now, int) or isinstance(now, bool):
            raise TypeError("now 必须是整数槽")
        self.tasks: list[Task] = list(tasks)
        self.busy: list[Busy] = list(busy)
        self.now: int = now
        self.rule: str = rule
        self.last_result: PlanResult | None = None
        self.timeline: Timeline | None = None

    # ------------------------------------------------------------------
    # 规则/会议
    # ------------------------------------------------------------------
    def set_rule(self, rule: str) -> None:
        """切换规则（不会自动重排；界面切换后调用 plan()）。"""
        self._rule_spec(rule)  # 未知规则在这里抛清晰的 ValueError
        self.rule = rule

    @staticmethod
    def _rule_spec(rule: str) -> RuleSpec:
        """从规则注册表取 RuleSpec；未知规则由 get_rule 抛 ValueError。"""
        return get_rule(rule)

    def add_busy(
        self, title: str, start: int, end: int, kind: str = "custom"
    ) -> PlanResult:
        """加入一段通用占用（不限于会议），校验后重排未来。

        ``kind`` 是任意非空分类标签（如 ``"外出"``、``"设备检修"``、
        ``"医院预约"``、``"meeting"``）；调度/时间轴对所有 kind 一视同仁。
        占用不得与任何已有忙块重叠（与旧任务排块重叠可以，因为 plan 会重排）。
        成功自动分配唯一 id ``busy-<n>``，返回新的 PlanResult。
        """
        if not isinstance(title, str) or not title.strip():
            raise ValueError("占用标题必须是非空字符串")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("占用 kind 必须是非空字符串（不能为空/纯空白/非字符串）")
        if is_reserved_busy_kind(kind):
            raise ValueError(
                "占用 kind 不能使用 'free'/'task'："
                "这两个名称保留给时间轴内部，不能作为占用类别"
            )
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
        ):
            raise ValueError("占用 start/end 必须是整数槽")
        if not (0 <= start < end <= WEEK_SLOTS):
            raise ValueError(
                f"占用时间 [{start}, {end}) 必须满足 0 <= start < end <= {WEEK_SLOTS}"
            )
        for block in self.busy:
            if block.start < end and start < block.end:
                raise ValueError(
                    f"占用与已有安排重叠：「{block.title}」"
                    f" {_slot_label(block.start)}–{_slot_label(block.end)}"
                )

        used = {block.id for block in self.busy}
        index = 1
        while f"busy-{index}" in used:
            index += 1
        block = Busy(
            id=f"busy-{index}",
            title=title,
            start=start,
            end=end,
            kind=kind,
        )
        self.busy.append(block)
        try:
            return self.plan()
        except Exception:
            # 参数校验已过但后续 plan 仍可能失败（例如任务表本身不合法）。
            # 失败时把刚加入的占用撤掉，保持 busy 与上一次结果一致。
            try:
                self.busy.remove(block)
            except ValueError:
                pass
            raise

    def add_meeting(self, title: str, start: int, end: int) -> PlanResult:
        """向后兼容的薄包装：等价于 ``add_busy(title, start, end, kind="meeting")``。

        新代码请使用通用接口 :meth:`add_busy`；这里只保留旧名字。
        """
        return self.add_busy(title, start, end, kind="meeting")

    # ------------------------------------------------------------------
    # 主算法
    # ------------------------------------------------------------------
    def plan(self) -> PlanResult:
        """纯重算：从 self.busy 重建时间轴，重新排所有未完成任务。"""
        rule = self.rule
        spec = self._rule_spec(rule)

        tasks = list(self.tasks)
        if any(not isinstance(task, Task) for task in tasks):
            raise TypeError("self.tasks 只能包含 Task")
        ids = [task.id for task in tasks]
        if len(set(ids)) != len(ids):
            raise ValueError("任务 id 不能重复")

        busy_snapshot = list(self.busy)
        timeline = Timeline(busy_snapshot, WEEK_SLOTS)
        warnings: list[str] = []
        scan_start = min(max(self.now, 0), WEEK_SLOTS)

        # ---- 1. 状态初始化 -------------------------------------------------
        states: dict[str, _State] = {}
        for task in tasks:
            if task.is_done:
                states[task.id] = _State(task, 0, status="done", reason="")
            else:
                states[task.id] = _State(task, task.remaining)

        unfinished = [task for task in tasks if not task.is_done]
        unfinished_ids = {task.id for task in unfinished}
        done_ids = {task.id for task in tasks if task.is_done}

        # ---- 2. 未完成任务建依赖图 ----------------------------------------
        edges: list[tuple[str, str]] = []
        missing: dict[str, list[str]] = {}
        for task in unfinished:
            seen_deps: set[str] = set()
            for dep in task.deps:
                if dep in seen_deps:
                    continue
                seen_deps.add(dep)
                if dep in unfinished_ids:
                    edges.append((dep, task.id))
                elif dep in done_ids:
                    continue  # 前置已经完成，天然满足
                else:
                    missing.setdefault(task.id, []).append(dep)
        for tid, deps in missing.items():
            for dep in deps:
                warnings.append(
                    f"任务「{states[tid].task.title}」的前置「{dep}」不存在，按无法排入处理"
                )

        graph = DependencyGraph([task.id for task in unfinished], edges)
        topo, cycle_nodes = graph.kahn()

        # ---- 3. 环上任务 → 循环依赖；环的下游 → 前置任务无法排入 ---------
        cycle_set = set(cycle_nodes)
        for tid in cycle_nodes:
            path = _cycle_witness(graph.adj, tid, cycle_set)
            states[tid].status = "blocked"
            states[tid].reason = "循环依赖：" + " → ".join(_shorten_cycle(path))
        for tid in graph.descendants(cycle_nodes):
            state = states[tid]
            if state.status == "pending":
                state.status = "blocked"
                state.reason = "前置任务无法排入"

        # 前置 id 不存在的任务同样阻塞，并沿邻接边把下游标成前置阻塞。
        if missing:
            for tid in missing:
                if states[tid].status == "pending":
                    states[tid].status = "blocked"
                    states[tid].reason = "前置任务无法排入"
            for tid in graph.descendants(missing):
                state = states[tid]
                if state.status == "pending":
                    state.status = "blocked"
                    state.reason = "前置任务无法排入"

        # ---- 4. deadline <= now 直接 late（并阻塞下游）--------------------
        overdue = [
            task.id
            for task in unfinished
            if states[task.id].status == "pending" and task.deadline <= self.now
        ]
        for tid in overdue:
            states[tid].status = "late"
            states[tid].reason = "截止时间已过"
        for tid in graph.descendants(overdue):
            state = states[tid]
            if state.status == "pending":
                state.status = "blocked"
                state.reason = "前置任务无法排入"

        active_ids = [
            task.id for task in unfinished if states[task.id].status == "pending"
        ]
        active_set = set(active_ids)

        # 每个活跃任务还有几个未完成前置（Kahn 的入度）。静态阻塞已把
        # 所有“依赖无法满足”的活跃候选清掉，所以这里可以放心用原始入度。
        indegree_left = {tid: graph.indegree[tid] for tid in active_ids}

        # ---- 5. 就绪堆与键函数 --------------------------------------------
        heap = IndexedMinHeap()
        entries: dict[str, HeapEntry] = {}

        def compute_slack(task: Task, remaining: int, pos: int) -> int:
            start = max(pos, task.release)
            if task.deadline <= start:
                return -1
            end = min(task.deadline, timeline.horizon_end)
            if end <= start:
                return -1
            return timeline.free_slots(start, end) - remaining

        def make_entry(tid: str, pos: int) -> HeapEntry:
            task = states[tid].task
            remaining = states[tid].remaining
            slack = compute_slack(task, remaining, pos)
            # 优先级键完全由 rules 注册表里的 RuleSpec.key_fn 决定；
            # 这里不再写 if rule == "deadline" 选键。
            key = spec.key_fn(tid, task.deadline, task.difficulty, slack, task.importance)
            entry = HeapEntry(
                task_id=tid,
                title=task.title,
                key=key,
                slack=slack,
                deadline=task.deadline,
                difficulty=task.difficulty,
                importance=task.importance,
            )
            entries[tid] = entry
            return entry

        def add_ready(tid: str, pos: int) -> None:
            entry = make_entry(tid, pos)
            heap.push(tid, entry.key)

        def refresh(pos: int) -> None:
            # 空档变化后必须刷新每个就绪任务的 slack 与堆键（原地 update）。
            for _, tid in heap.entries():
                entry = make_entry(tid, pos)
                heap.update(tid, entry.key)

        def drop_ready(tid: str) -> None:
            if tid in heap:
                heap.remove(tid)
            entries.pop(tid, None)

        def block_descendants(tid: str) -> None:
            for desc in graph.descendants([tid]):
                state = states[desc]
                if state.status == "pending":
                    state.status = "blocked"
                    state.reason = "前置任务无法排入"
                    drop_ready(desc)

        def fail(tid: str, reason: str) -> None:
            state = states[tid]
            if state.status not in ("pending", "late", "partial"):
                return
            # 已排了一部分却无法按时完成 → partial；完全没排入 → late。
            state.status = "partial" if state.placed > 0 else "late"
            state.reason = reason
            drop_ready(tid)
            block_descendants(tid)

        # 初始入度为 0 的未完成任务进堆（键先按 now 处算一次）。
        for tid in active_ids:
            if indegree_left[tid] == 0:
                add_ready(tid, scan_start)

        # ---- 6. 决策过程 ---------------------------------------------------
        blocks: list[PlanBlock] = []
        decisions: list[Decision] = []
        cursor = scan_start

        while cursor < WEEK_SLOTS and len(heap) > 0:
            free_segments = timeline.free_segments(cursor, WEEK_SLOTS)
            if not free_segments:
                break
            gap_start, gap_end = free_segments[0]
            cursor = gap_start

            # 在当前空档内反复做决策，直到空档填满或堆空/无人可放。
            while cursor < gap_end and len(heap) > 0:
                refresh(cursor)  # 空档变化后刷新所有就绪任务的键
                heap_before = [entries[tid] for _, tid in heap.entries()]
                candidates = sorted(heap_before, key=lambda entry: entry.key)

                chosen: HeapEntry | None = None
                skipped: list[tuple[str, str]] = []

                # 按优先级扫描候选：先剔除已不可能按时完成的，再跳过当前
                # 空档放不下但以后仍有机会的，第一个放得进当前空档的就是本次选择。
                for entry in candidates:
                    tid = entry.task_id
                    state = states[tid]
                    if state.status != "pending":
                        continue
                    task = state.task
                    remaining = state.remaining
                    start = max(cursor, task.release)

                    if task.deadline <= start:
                        if task.deadline <= self.now:
                            reason = "截止时间已过"
                        elif task.release >= task.deadline:
                            reason = "最早开始时间不早于截止时间"
                        else:
                            reason = "截止时间已过"
                        fail(tid, reason)
                        skipped.append((tid, reason))
                        continue

                    if task.continuous:
                        fits_now = (
                            task.release <= cursor
                            and cursor + remaining <= gap_end
                            and cursor + remaining <= task.deadline
                        )
                        if fits_now:
                            chosen = entry
                            break
                        if not _continuous_can_finish(
                            timeline, start, min(task.deadline, WEEK_SLOTS), remaining
                        ):
                            reason = _no_block_reason(remaining)
                            fail(tid, reason)
                            skipped.append((tid, reason))
                            continue
                        # 以后仍有机会，本轮先跳过，仍留在堆里。
                        if task.release > cursor:
                            skipped.append(
                                (tid, f"要到 {_slot_label(task.release)} 才能开始")
                            )
                        else:
                            skipped.append(
                                (
                                    tid,
                                    "当前空档放不下"
                                    f"（需连续 {remaining * MINUTES_PER_SLOT} 分钟，"
                                    f"此处只剩 {(gap_end - cursor) * MINUTES_PER_SLOT} 分钟）",
                                )
                            )
                        continue

                    # 可拆分任务：slack < 0 即不可能按时完成；否则当前空档可以放入。
                    if entry.slack < 0:
                        reason = "截止前可用时间不足"
                        fail(tid, reason)
                        skipped.append((tid, reason))
                        continue
                    if task.release <= cursor:
                        chosen = entry
                        break
                    skipped.append((tid, f"要到 {_slot_label(task.release)} 才能开始"))

                if chosen is None:
                    # 如果有候选只是还没到 release，先推进到最早可开始时刻，
                    # 前面这一小段可以留给优先级更低且已经就绪的任务。
                    next_pos: int | None = None
                    for entry in candidates:
                        state = states[entry.task_id]
                        if state.status != "pending":
                            continue
                        task = state.task
                        release = task.release
                        if not (cursor < release < gap_end) or task.deadline <= release:
                            continue
                        if task.continuous:
                            if (
                                release + state.remaining <= gap_end
                                and release + state.remaining <= task.deadline
                            ):
                                if next_pos is None or release < next_pos:
                                    next_pos = release
                        elif entry.slack >= 0:
                            if next_pos is None or release < next_pos:
                                next_pos = release
                    if next_pos is not None and next_pos > cursor:
                        cursor = next_pos
                        continue
                    cursor = gap_end
                    break

                # ---- 放置选中的任务 -------------------------------------
                tid = chosen.task_id
                state = states[tid]
                task = state.task
                remaining = state.remaining
                if task.continuous:
                    length = remaining
                else:
                    length = min(
                        remaining, gap_end - cursor, task.deadline - cursor
                    )
                # 理论上一定 > 0（fits_now/slack>=0 保证）；保险起见防御异常数据。
                if length <= 0:
                    fail(tid, "截止前可用时间不足")
                    continue
                placed_end = cursor + length

                timeline.mark(cursor, placed_end, "task", tid)
                state.blocks.append((cursor, placed_end))
                state.placed += length
                state.remaining -= length
                blocks.append(
                    PlanBlock(
                        task_id=tid,
                        title=task.title,
                        start=cursor,
                        end=placed_end,
                        color_key=tid,
                    )
                )

                note = self._make_note(rule, chosen, candidates, skipped, states)
                decisions.append(
                    Decision(
                        at=cursor,
                        rule=rule,
                        chosen_task_id=tid,
                        chosen_title=task.title,
                        gap=(gap_start, gap_end),
                        placed=(cursor, placed_end),
                        heap_before=heap_before,
                        candidates=candidates,
                        note=note,
                        skipped=list(skipped),
                    )
                )

                cursor = placed_end
                if state.remaining == 0:
                    state.status = "scheduled"
                    state.reason = ""
                    drop_ready(tid)
                    # 完成 → 解锁后继；全部前置完成的才进堆。
                    for nxt in graph.adj.get(tid, ()):
                        if nxt in active_set and states[nxt].status == "pending":
                            indegree_left[nxt] -= 1
                            if indegree_left[nxt] == 0:
                                add_ready(nxt, cursor)

        # ---- 7. 扫完所有空档后的收尾归类 ---------------------------------
        # 按拓扑序处理，保证“前置无法排入”的下游先被 fail() 的传播标成 blocked，
        # 而不是被误标成 late。
        for tid in topo:
            state = states[tid]
            if state.status != "pending":
                continue
            task = state.task
            if task.deadline <= self.now:
                reason = "截止时间已过"
            elif state.placed > 0:
                reason = "截止前可用时间不足"
            elif task.continuous:
                reason = _no_block_reason(state.remaining)
            else:
                reason = "截止前可用时间不足"
            fail(tid, reason)
        # 兜底：万一有不在 topo 中的 pending（正常不会发生），也给出原因。
        for tid, state in states.items():
            if state.status == "pending":
                fail(tid, "截止前可用时间不足")

        # ---- 8. 组装 PlanResult -------------------------------------------
        task_views: list[TaskView] = []
        for task in tasks:
            state = states[task.id]
            task_views.append(
                TaskView(
                    task=task,
                    status=state.status,
                    placed_slots=state.placed,
                    reason=state.reason,
                    blocks=list(state.blocks),
                )
            )
        unscheduled = [
            view
            for view in task_views
            if view.status not in ("done", "scheduled")
        ]

        total_tasks = len(task_views)
        done_tasks = sum(1 for v in task_views if v.status == "done")
        scheduled_tasks = sum(1 for v in task_views if v.status == "scheduled")
        partial_tasks = sum(1 for v in task_views if v.status == "partial")
        pending_tasks = sum(1 for v in task_views if v.status == "pending")
        blocked_tasks = sum(1 for v in task_views if v.status == "blocked")
        late_tasks = sum(1 for v in task_views if v.status == "late")
        scheduled_slots = sum(view.placed_slots for view in task_views)
        metrics = {
            "total_tasks": total_tasks,
            "done_tasks": done_tasks,
            "scheduled_tasks": scheduled_tasks,
            "late_tasks": late_tasks,
            "blocked_tasks": blocked_tasks,
            "scheduled_minutes": scheduled_slots * MINUTES_PER_SLOT,
            "free_minutes": timeline.free_slots(scan_start, WEEK_SLOTS)
            * MINUTES_PER_SLOT,
            "rule_label": spec.label,
            # 以下为扩展指标：
            "partial_tasks": partial_tasks,
            "pending_tasks": pending_tasks,
            "unscheduled_tasks": len(unscheduled),
            # “无法按时”的合计口径（late + partial + pending + blocked）。
            "unable_tasks": len(unscheduled),
            "free_minutes_week": timeline.free_slots(0, WEEK_SLOTS)
            * MINUTES_PER_SLOT,
        }

        validation_errors = timeline.validate()
        if validation_errors:
            warnings.extend(f"时间轴自检失败：{msg}" for msg in validation_errors)

        result = PlanResult(
            rule=rule,
            now=self.now,
            blocks=blocks,
            task_views=task_views,
            decisions=decisions,
            unscheduled=unscheduled,
            metrics=metrics,
            warnings=warnings,
            busy=busy_snapshot,
        )
        self.last_result = result
        self.timeline = timeline
        return result

    # ------------------------------------------------------------------
    # 解释文案
    # ------------------------------------------------------------------
    @staticmethod
    def _make_note(
        rule: str,
        chosen: HeapEntry,
        candidates: list[HeapEntry],
        skipped: list[tuple[str, str]],
        states: dict[str, _State],
    ) -> str:
        """生成决策现场的一句解释（可读、含被跳过原因，给右侧解释卡）。

        文案由规则自己的 ``RuleSpec.note_fn`` 产生——调度器不再按规则名
        写 if/else。第三方规则没提供 ``note_fn`` 时退回到一句通用说明。
        """
        spec = get_rule(rule)
        if spec.note_fn is None:
            return f"按{spec.short}排序，先排 {chosen.title}。"
        status_by_id = {tid: state.status for tid, state in states.items()}
        return spec.note_fn(
            chosen=chosen,
            candidates=candidates,
            skipped=skipped,
            status_by_id=status_by_id,
        )


__all__ = ["Scheduler", "FINAL_STATUSES"]
