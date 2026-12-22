"""个人时间规划与动态重排 · 后端服务门面（application layer）。

界面只依赖本模块：``PlanSession`` 编排核心算法（Scheduler / Timeline /
DependencyGraph / rules），并把一次计划连同时间轴、依赖图和规则选项打包成
只读快照 ``SessionSnapshot``。UI 不再直接持有 Scheduler、不直接 import
models / scheduler / graph / timeline / heap / rules / demo_data，也不自己做
建图、拓扑排序、时间轴遍历或任务追加；这些都由本模块提供。

依赖方向是单向的::

    app.py（界面） → session.py（服务） → scheduler / timeline / graph / heap /
                                             rules / models / demo_data

``session.py`` 不包含调度规则（规则在 rules.py 与 scheduler.py），只做校验、
编排与视图组装；core 模块也不会反向 import session。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

from .demo_data import make_scheduler
from .graph import DependencyGraph
from .models import (
    DAY_NAMES_CN,
    DEFAULT_RULE,
    MINUTES_PER_SLOT,
    SLOTS_PER_HOUR,
    SLOTS_PER_DAY,
    WEEK_SLOTS,
    HeapEntry,
    PlanResult,
    Task,
    format_clock,
    is_reserved_busy_kind,
)
from .rules import RuleOption, RulePresentation, get_rule, rule_options
from .scheduler import Scheduler
from .timeline import Timeline

#: 三种演示预设（仅 preset 名；不代表调度/时间轴里的 kind 枚举）。
PRESET_STATES = ("initial", "meeting", "slack")

# ----------------------------------------------------------------------
# 界面展示辅助（唯一事实来源；app 只负责绘制）
# ----------------------------------------------------------------------
# 这些常量 / 纯函数把「槽 ↔ 钟点 / 星期」「状态中文名」「内置 kind 中文名」
# 从 models 的槽口径换算成界面文案。app.py 不再自己定义一份 96 / 672，
# 也不自己写状态名或 kind 名 —— 规则、时间粒度或文案要改时只改这一层。

#: 每天可排窗口 [07:00, 23:00) 的槽边界（一天 96 槽，每槽 15 分钟）。
DAY_START_SLOT = 7 * SLOTS_PER_HOUR
DAY_END_SLOT = 23 * SLOTS_PER_HOUR

#: 一周七天的中文名（0=周一 … 6=周日），与 models.DAY_NAMES_CN 同一对象。
DAYS = DAY_NAMES_CN

#: TaskView.status → 中文状态名（界面标签的唯一来源；配色仍由界面按状态取）。
STATUS_LABELS: dict[str, str] = {
    "done": "已完成",
    "scheduled": "已排",
    "partial": "部分排入",
    "blocked": "受阻",
    "late": "未排入",
    "pending": "待排",
}

#: 内置 kind 的中文名（Busy.kind 仍是任意字符串，未知值原样显示）。
BUILTIN_KIND_LABELS: dict[str, str] = {
    "class": "课程",
    "meeting": "会议",
    "rest": "休息",
    "completed": "已完成",
    "custom": "其他占用",
    "task": "任务",
    "free": "空闲",
}


def kind_label(kind) -> str:
    """内置 kind 用固定中文名；未知 kind 原样显示（空/None 兜底为其他占用）。"""
    if isinstance(kind, str) and kind in BUILTIN_KIND_LABELS:
        return BUILTIN_KIND_LABELS[kind]
    if kind is None or str(kind).strip() == "":
        return "其他占用"
    return str(kind)


def slot_day(slot: int) -> int:
    """槽号 → 第几天（0=周一 … 7=一周终点 672 所在的天；不夹到 6）。"""
    return int(slot) // SLOTS_PER_DAY


def slot_time(slot: int) -> str:
    """槽号 → 当天钟点 ``HH:MM``（跨天回绕；负槽按一天取模，不改用户数据）。"""
    value = int(slot)
    if value < 0:
        value %= SLOTS_PER_DAY
    return format_clock(value)


def day_time(slot: int) -> str:
    """槽号 → ``"周三 14:00"``；超出 0..6 天的槽显示为 ``"第N天 HH:MM"``。"""
    day = slot_day(slot)
    name = DAY_NAMES_CN[day] if 0 <= day < len(DAY_NAMES_CN) else f"第{day + 1}天"
    return f"{name} {slot_time(slot)}"


def parse_day_time(day: int, text: str) -> int:
    """界面表单的宽松钟点解析：``"16"`` / ``"16:00"`` → 当天的槽号。

    与 models.parse_time（``"Mon 16:00"`` 英文星期）不同，这是界面弹窗用的
    「第几天 + HH:MM」输入；空值 / 格式错 / 非 15 分钟倍数都抛 ValueError，
    文案直接给用户看。
    """
    raw = str(text).strip().replace("：", ":").replace("．", ".")
    if not raw:
        raise ValueError("请填写时间，例如 16:00")
    match = re.fullmatch(r"(\d{1,2})(?::(\d{1,2}))?", raw)
    if not match:
        raise ValueError("时间格式应为 HH:MM，例如 16:00")
    hours = int(match.group(1))
    minutes = int(match.group(2) or 0)
    if not 0 <= hours <= 23:
        raise ValueError("小时需在 00–23 之间")
    if minutes not in (0, 15, 30, 45):
        raise ValueError("分钟需为 15 的倍数（00 / 15 / 30 / 45）")
    return int(day) * SLOTS_PER_DAY + hours * SLOTS_PER_HOUR + minutes // MINUTES_PER_SLOT


def fmt_duration(minutes: int) -> str:
    """分钟数 → 界面时长写法：``90`` → ``"1 小时 30 分"``，``120`` → ``"2 小时"``。"""
    minutes = int(minutes)
    if minutes < 60:
        return f"{minutes} 分钟"
    hours, rest = divmod(minutes, 60)
    if rest == 0:
        return f"{hours} 小时"
    return f"{hours} 小时 {rest} 分"


@dataclass
class TimelineNodeView:
    """时间轴上一个真实链表结点的只读包装（prev/next 指向相邻包装对象）。

    ``index`` 从 0 开始；首结点 ``prev is None``，末结点 ``next is None``。
    ``kind`` 原样来自 Timeline（"free" / "task" / 任意 Busy.kind）。
    """

    index: int
    start: int
    end: int
    kind: str
    ref: str | None
    prev: "TimelineNodeView | None" = field(default=None, repr=False, compare=False)
    next: "TimelineNodeView | None" = field(default=None, repr=False, compare=False)


@dataclass
class GraphNodeView:
    """依赖图的一个任务结点视图。

    ``remaining_deps``：尚未完成的前置数（前置任务 done < duration 的前置数，
    与界面「入度 x/y」口径一致）；``total_deps``：有效前置总数（去重）；
    ``layer``：无前置为 0，否则 1 + 前置层深最大值（成环时安全截断）。
    """

    id: str
    title: str
    status: str
    remaining_deps: int
    total_deps: int
    layer: int


@dataclass
class GraphViewData:
    """整张依赖图的只读视图（空任务时各字段为空，adjacency 为 {}）。"""

    nodes: tuple[GraphNodeView, ...]
    edges: tuple[tuple[str, str], ...]
    adjacency: dict[str, tuple[str, ...]]
    topo: tuple[str, ...]
    cycle_nodes: tuple[str, ...]


@dataclass
class SessionSnapshot(PlanResult):
    """一次会话操作后的完整只读快照（继承 PlanResult 的原有字段）。

    继承字段：``rule, now, blocks, task_views, decisions, unscheduled,
    metrics, warnings, busy``。新增字段都有默认值：
      tasks               全部任务（tuple[Task]，顺序同 task_views）
      rule_options        规则选项（tuple[RuleOption]：id/label/short/hint）
      timeline_nodes      整周时间轴结点（tuple[TimelineNodeView]）
      total_chain_nodes   时间轴真实结点总数
      graph               依赖图视图 GraphViewData（没有任务时也是空图对象）
      last_added_task_id  仅 add_task 返回的快照上为新任务 id，其余为 None
      rule_label          当前规则中文名（如「截止时间优先」）
      rule_presentation   当前规则的只读展示元数据（助记短句 / 键说明 /
                          堆结点与候选行的键文本函数）；界面不再按规则名分支
    """

    tasks: tuple[Task, ...] = ()
    rule_options: tuple[RuleOption, ...] = ()
    timeline_nodes: tuple[TimelineNodeView, ...] = ()
    total_chain_nodes: int = 0
    graph: GraphViewData | None = None
    last_added_task_id: str | None = None
    rule_label: str = ""
    rule_presentation: RulePresentation | None = None


# ----------------------------------------------------------------------
# 视图组装（薄函数，不含调度逻辑）
# ----------------------------------------------------------------------


def _timeline_node_views(timeline: Timeline) -> tuple[TimelineNodeView, ...]:
    """把 Timeline.iter_nodes() 包装成带 prev/next 的视图对象。"""
    nodes = list(timeline.iter_nodes())
    views = [
        TimelineNodeView(
            index=index,
            start=node.start,
            end=node.end,
            kind=node.kind,
            ref=node.ref,
        )
        for index, node in enumerate(nodes)
    ]
    for index, view in enumerate(views):
        if index > 0:
            view.prev = views[index - 1]
        if index + 1 < len(views):
            view.next = views[index + 1]
    return tuple(views)


def _compute_layers(tasks: list[Task], deps_map: dict[str, list[str]]) -> dict[str, int]:
    """最长前置链层深：无前置=0；DAG 上收敛；有环时有上限、不会递归爆栈。"""
    layers = {task.id: 0 for task in tasks}
    limit = len(tasks)
    if limit == 0:
        return layers
    # 做最长路松弛；最多 limit 轮。DAG 一定收敛到最长前置链，
    # 有环时值不会无限增长（封顶 limit），仅用于布局，不参与调度。
    for _ in range(limit):
        changed = False
        for task in tasks:
            best = 0
            for dep in deps_map[task.id]:
                candidate = layers[dep] + 1
                if candidate > best:
                    best = candidate
            if best > limit:
                best = limit
            if best > layers[task.id]:
                layers[task.id] = best
                changed = True
        if not changed:
            break
    return layers


def _shareable_entry(entry) -> bool:
    """能否在快照间复用该 HeapEntry（frozen 且 key 只由不可变标量组成）。

    内置两条规则的键是 ``tuple[int, int, str]``。第三方规则的 key_fn 若返回
    了含可变对象的元组（少见，也哈希不了），就不复用——那类条目仍走完整
    deepcopy，保证「改快照不回写会话」的隔离契约对任意规则都成立。
    """
    if not isinstance(entry, HeapEntry):
        return False
    key = entry.key
    return (
        isinstance(key, tuple)
        and all(isinstance(part, (bool, int, float, str)) for part in key)
    )


def _graph_view(result: PlanResult) -> GraphViewData:
    """根据 result.task_views 里的 tasks/deps 建立依赖图视图。

    * 结点 = 全部任务（含 done，演示数据为 7 个）；
    * 边 = (依赖, 当前任务)，只保留指向已知任务的边并去重；
      已完成任务自己声明的 deps 不再参与调度，也不画成边（否则会制造
      调度器不认可的环）；其它未完成任务指向已完成前置的边仍保留，
      表示「这个前置已做好」，与调度结果一致；
    * adjacency 为「前置 → 后继 tuple」，包含所有任务键（孤立任务为空元组）；
    * topo / cycle_nodes 直接来自 DependencyGraph.kahn()。
    """
    task_views = list(result.task_views)
    tasks = [view.task for view in task_views]
    if not tasks:
        return GraphViewData(nodes=(), edges=(), adjacency={}, topo=(), cycle_nodes=())

    by_id = {task.id: task for task in tasks}
    status_by_id = {view.task.id: view.status for view in task_views}
    deps_map: dict[str, list[str]] = {}
    edges: list[tuple[str, str]] = []
    adjacency: dict[str, list[str]] = {task.id: [] for task in tasks}
    active_deps: dict[str, list[str]] = {}

    for view in task_views:
        task = view.task
        valid_deps: list[str] = []
        seen: set[str] = set()
        for dep in task.deps:
            if dep in by_id and dep not in seen:
                seen.add(dep)
                valid_deps.append(dep)
        deps_map[task.id] = valid_deps
        if task.is_done:
            # 调度器只对未完成任务建依赖图（已完成任务不扫 deps）；
            # 展示图同样不把这些 deps 画成约束边，否则可能出现假环。
            active_deps[task.id] = []
            continue
        active_deps[task.id] = valid_deps
        for dep in valid_deps:
            edges.append((dep, task.id))
            adjacency[dep].append(task.id)

    graph = DependencyGraph([task.id for task in tasks], edges)
    topo, cycles = graph.kahn()
    # 层深按图中实际参与约束的边（未完成任务的 deps）计算。
    layers = _compute_layers(tasks, active_deps)

    nodes = tuple(
        GraphNodeView(
            id=task.id,
            title=task.title,
            status=status_by_id.get(task.id, "pending"),
            remaining_deps=(
                0 if task.is_done else
                sum(1 for dep in deps_map[task.id] if not by_id[dep].is_done)
            ),
            total_deps=len(deps_map[task.id]),
            layer=layers[task.id],
        )
        for task in tasks
    )
    return GraphViewData(
        nodes=nodes,
        edges=tuple(edges),
        adjacency={tid: tuple(kids) for tid, kids in adjacency.items()},
        topo=tuple(topo),
        cycle_nodes=tuple(cycles),
    )


def _snapshot_from(
    scheduler: Scheduler,
    result: PlanResult,
    last_added_task_id: str | None = None,
) -> SessionSnapshot:
    """把 core 的 PlanResult + 当前时间轴组装成 SessionSnapshot。

    返回值是一个**深拷贝**的独立快照：不共享 Scheduler/PlanResult 里的
    Task/Busy/TaskView/PlanBlock/Decision 等可变对象。调用方改旧快照不会
    回写活动会话、下一次 plan 或后续快照。

    唯一被复用的对象是 frozen 的 ``HeapEntry``（Decision.heap_before /
    candidates 里同一批条目）。它们是只读值对象，没有可写字段，因此让
    deepcopy 直接引用它们既不改隔离语义，也避免为每一步决策重复复制
    O(候选数) 个不可变条目——千级任务时快照构造从数秒降到百毫秒级。
    """
    immutable: dict[int, object] = {}
    for decision in result.decisions:
        for entry in decision.heap_before:
            if _shareable_entry(entry):
                immutable[id(entry)] = entry
        for entry in decision.candidates:
            if _shareable_entry(entry):
                immutable[id(entry)] = entry
    detached = copy.deepcopy(result, immutable)
    timeline = scheduler.timeline
    if timeline is None:  # 理论上 plan() 后一定有；保守兜底不影响正常路径。
        timeline = Timeline(list(detached.busy), WEEK_SLOTS)
    node_views = _timeline_node_views(timeline)
    block_views = list(detached.task_views)
    spec = get_rule(detached.rule)
    rule_label = detached.metrics.get("rule_label") or spec.label
    return SessionSnapshot(
        rule=detached.rule,
        now=detached.now,
        blocks=list(detached.blocks),
        task_views=block_views,
        decisions=list(detached.decisions),
        unscheduled=list(detached.unscheduled),
        metrics=dict(detached.metrics),
        warnings=list(detached.warnings),
        busy=list(detached.busy),
        tasks=tuple(view.task for view in block_views),
        rule_options=rule_options(),
        timeline_nodes=node_views,
        total_chain_nodes=len(node_views),
        graph=_graph_view(detached),
        last_added_task_id=last_added_task_id,
        rule_label=rule_label,
        rule_presentation=spec.presentation,
    )


# ----------------------------------------------------------------------
# 会话门面
# ----------------------------------------------------------------------


class PlanSession:
    """有状态的排程会话：唯一对界面公开的后端对象。

    只暴露方法：``reset`` / ``set_rule`` / ``add_busy`` / ``add_task`` /
    ``snapshot``。内部的 Scheduler 是私有的；核心状态只通过返回的
    SessionSnapshot 暴露。所有会改变计划的方法都直接返回新的快照。
    """

    def __init__(
        self, data_path: str | Path | None = None, state: str = "initial"
    ) -> None:
        self._data_path: Path | None = (
            Path(data_path) if data_path is not None else None
        )
        self._sched: Scheduler | None = None
        self._result: PlanResult | None = None
        self.reset(state)

    # ---- 预设 ----------------------------------------------------------
    def reset(self, state: str = "initial") -> SessionSnapshot:
        """回到干净演示数据；state 仅 preset 名：initial / meeting / slack。

        * initial：默认规则（deadline）＋未插入会议；
        * meeting：在 ``now`` 当天的 16:00–17:00（``[16:00, 17:00)`` 槽）
          额外 ``add_busy("临时会议", ..., kind="meeting")``；
        * slack：在 meeting 基础上切到 slack 规则。
        每次都重建全新 Scheduler；失败（未知 state/数据错误）不会破坏旧状态。
        """
        if state not in PRESET_STATES:
            raise ValueError(
                f"未知预设 state：{state!r}；可选：{', '.join(PRESET_STATES)}"
            )
        scheduler = make_scheduler(path=self._data_path, rule=DEFAULT_RULE)
        result = scheduler.plan()
        if state in ("meeting", "slack"):
            day_start = (result.now // SLOTS_PER_DAY) * SLOTS_PER_DAY
            meeting_start = day_start + 16 * 4  # 当天 16:00
            result = scheduler.add_busy(
                "临时会议", meeting_start, meeting_start + 4, kind="meeting"
            )
        if state == "slack":
            scheduler.set_rule("slack")
            result = scheduler.plan()
        self._sched = scheduler
        self._result = result
        return _snapshot_from(scheduler, result)

    # ---- 规则 ----------------------------------------------------------
    def set_rule(self, rule: str) -> SessionSnapshot:
        """切换规则并立即重排，返回新快照；未知规则抛 ValueError 且状态不变。"""
        scheduler = self._require_scheduler()
        scheduler.set_rule(rule)
        result = scheduler.plan()
        self._result = result
        return _snapshot_from(scheduler, result)

    # ---- 占用 ----------------------------------------------------------
    def add_busy(
        self, title: str, start: int, end: int, kind: str = "custom"
    ) -> SessionSnapshot:
        """加入一段任意 kind 的占用并重排（参数错误/重叠抛 ValueError 且不污染）。"""
        scheduler = self._require_scheduler()
        if is_reserved_busy_kind(kind):
            raise ValueError(
                "占用 kind 不能使用 'free'/'task'："
                "这两个名称保留给时间轴内部，不能作为占用类别"
            )
        result = scheduler.add_busy(title, start, end, kind=kind)
        self._result = result
        return _snapshot_from(scheduler, result)

    # ---- 任务 ----------------------------------------------------------
    def add_task(
        self,
        *,
        title: str,
        duration: int,
        deadline: int,
        difficulty: int = 1,
        importance: int = 3,
        continuous: bool = True,
        deps: tuple[str, ...] = (),
        release: int = 0,
        category: str = "",
        done: int = 0,
        id: str | None = None,
    ) -> SessionSnapshot:
        """校验并追加任务，随后重排；成功快照的 last_added_task_id 即新 id。

        时长单位是槽（15 分钟）；id 省略时生成当前未被占用的最小 ``t<n>``
        （t1、t2、…）。任何校验失败都抛 ValueError，且任务列表/结果不变。
        """
        scheduler = self._require_scheduler()
        if not isinstance(title, str) or not title.strip():
            raise ValueError("任务标题必须是非空字符串")
        existing_ids = {task.id for task in scheduler.tasks}
        if id is None:
            number = 1
            while f"t{number}" in existing_ids:
                number += 1
            task_id = f"t{number}"
        else:
            if not isinstance(id, str) or not id.strip():
                raise ValueError("任务 id 必须是非空字符串")
            if id in existing_ids:
                raise ValueError(f"任务 id 已存在：{id}")
            task_id = id
        if deps is None:
            deps = ()
        if isinstance(deps, str):
            raise ValueError("deps 必须是任务 id 的序列，不能是单个字符串")
        try:
            deps_tuple = tuple(deps)
        except TypeError as exc:
            raise ValueError("deps 必须是任务 id 的序列") from exc
        try:
            task = Task(
                id=task_id,
                title=title,
                duration=duration,
                deadline=deadline,
                difficulty=difficulty,
                importance=importance,
                continuous=continuous,
                deps=deps_tuple,
                done=done,
                category=category,
                release=release,
            )
        except (TypeError, ValueError) as exc:
            # 服务层统一向上抛 ValueError（UI 只需处理一种异常）。
            raise ValueError(str(exc)) from exc

        scheduler.tasks.append(task)
        try:
            result = scheduler.plan()
        except Exception:
            # 理论校验已在建 Task 时完成；万一下游出错则回滚，避免污染状态。
            try:
                scheduler.tasks.remove(task)
            except ValueError:
                pass
            try:
                self._result = scheduler.plan()
            except Exception:
                pass
            raise
        self._result = result
        return _snapshot_from(scheduler, result, last_added_task_id=task.id)

    # ---- 读取 ----------------------------------------------------------
    def snapshot(self) -> SessionSnapshot:
        """返回当前状态的快照（不重新排程，也不改变 last_added_task_id 之外的任何状态）。"""
        scheduler = self._require_scheduler()
        result = self._result
        if result is None:
            result = scheduler.plan()
            self._result = result
        return _snapshot_from(scheduler, result)

    def _require_scheduler(self) -> Scheduler:
        if self._sched is None:
            raise RuntimeError("会话尚未初始化")
        return self._sched


__all__ = [
    "PRESET_STATES",
    "BUILTIN_KIND_LABELS",
    "DAY_END_SLOT",
    "DAY_START_SLOT",
    "DAYS",
    "DEFAULT_RULE",
    "SLOTS_PER_DAY",
    "SLOTS_PER_HOUR",
    "STATUS_LABELS",
    "WEEK_SLOTS",
    "RuleOption",
    "RulePresentation",
    "TimelineNodeView",
    "GraphNodeView",
    "GraphViewData",
    "SessionSnapshot",
    "PlanSession",
    "day_time",
    "fmt_duration",
    "kind_label",
    "parse_day_time",
    "slot_day",
    "slot_time",
]
