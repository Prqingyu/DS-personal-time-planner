"""个人时间规划与动态重排 · 调度规则注册表（核心对外的稳定小接口）。

调度器的优先级键不再散落在 ``plan()`` 的 ``if rule == ...`` 里，而是集中在
本模块的 ``RuleSpec`` 注册表：

* ``deadline``：``(deadline, -importance, -difficulty, task_id)``；
* ``slack``：``(slack, deadline, -importance, -difficulty, task_id)``。

``importance`` 是用户给任务标的重要度（1–5，5 最重要，默认 3）。它不越过
所选规则的主键，只在规则打平时排在前面：截止规则看同截止，裕量规则看同
裕量、同截止。之后再比 ``difficulty``（难题优先），最后用 id 定一个固定次序。

每个 ``RuleSpec`` 有 ``id`` / ``label`` / ``short`` / ``hint`` / ``key_fn``，
并带两部分可选的展示元数据：

* ``note_fn(...)``：生成该规则下一步决策的解释文案（调度器只调用它，
  不再按规则名写 if/else）；
* ``presentation``：``RulePresentation``，给界面用的助记短句、键说明和
  几个纯文本格式化函数（不含任何 Tk / 颜色参数）。

``key_fn`` 的调用约定（位置参数或关键字都可）::

    key_fn(task_id=..., deadline=..., difficulty=..., slack=..., importance=...) -> tuple

其中 ``slack`` 由调度器按当前时间轴现场计算（槽，可为负数）。
前端的规则选项卡只需要 ``rule_options()`` 的四个只读字段，不必知道键的细节。

扩展：``with registered_rule(spec): ...`` 可临时注册第三条规则（退出即还原），
供扩展开发与测试使用；内置两条规则保持原有 id、顺序与文案不变。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

DEFAULT_RULE = "deadline"
_NEGATIVE_STATUSES = ("late", "partial", "blocked")


@dataclass(frozen=True)
class RuleOption:
    """规则选项的只读展示视图（前端直接用）。"""

    id: str
    label: str
    short: str
    hint: str


@dataclass(frozen=True)
class RulePresentation:
    """一条规则给界面用的只读展示信息（文案 + 纯文本格式化函数）。

    * ``mnemonic``：底栏规则助记短句（如「EDF: 先看截止」）；
    * ``keyline``：右栏「堆操作速记」里的键说明；
    * ``heap_text(entry)``：堆结点下方的键文本；
    * ``candidate_text(entry)``：候选排序行右侧的键文本；
    * ``fallback_note(title)``：决策没有 note 时的兜底解释；
    * ``heap_warn(entry)``：该结点的键是否应标成警告色（如裕量为负）。

    这些函数只读 ``HeapEntry`` 的字段（``deadline`` / ``deadline_clock`` /
    ``slack`` / ``slack_minutes`` / ``difficulty`` / ``importance``），不认识 Tk，
    也不返回颜色。
    界面拿到本对象后只决定字体与配色。
    """

    mnemonic: str
    keyline: str
    heap_text: Callable[[Any], str]
    candidate_text: Callable[[Any], str]
    fallback_note: Callable[[str], str]
    heap_warn: Callable[[Any], bool] = lambda entry: False  # noqa: E731


@dataclass(frozen=True)
class RuleSpec:
    """一条调度规则的完整定义（键函数 + 决策说明 + 展示元数据）。"""

    id: str
    label: str
    short: str
    hint: str
    key_fn: Callable[..., tuple]
    note_fn: Callable[..., str] | None = None
    presentation: RulePresentation | None = None

    @property
    def option(self) -> RuleOption:
        return RuleOption(self.id, self.label, self.short, self.hint)


# ---------------------------------------------------------------------------
# 展示文本的纯函数助手（只依赖 HeapEntry 的公开字段）
# ---------------------------------------------------------------------------


def _deadline_clock(entry: Any) -> str:
    """截止钟点 HH:MM（优先用 HeapEntry.deadline_clock，缺省按槽号现算）。"""
    try:
        clock = getattr(entry, "deadline_clock", None)
    except (TypeError, ValueError):
        # HeapEntry.deadline_clock 对负槽会抛错（format_clock 不接受负数）；
        # v9 界面的 slot_time 是按一天取模显示的（-1 → 23:45），这里沿用。
        clock = None
    if isinstance(clock, str) and clock:
        return clock
    try:
        minutes = (int(getattr(entry, "deadline", 0)) % 96) * 15
    except (TypeError, ValueError):
        return "--:--"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _slack_minutes(entry: Any) -> int:
    minutes = getattr(entry, "slack_minutes", None)
    if minutes is None:
        try:
            minutes = int(getattr(entry, "slack", 0)) * 15
        except (TypeError, ValueError):
            minutes = 0
    return int(minutes)


def _deadline_label(slot: Any) -> str:
    """槽 → 中文标签「周三 18:00」；一周外退化为钟点（与原调度器文案一致）。"""
    # 放在函数内导入：models 在模块级 import 本模块（DEFAULT_RULE / RULES），
    # 这里延迟到调用时再取格式化函数，避免循环导入。
    from .models import WEEK_SLOTS, format_time, slot_to_label_cn

    try:
        slot = int(slot)
    except (TypeError, ValueError):
        return str(slot)
    if 0 <= slot <= WEEK_SLOTS:
        return slot_to_label_cn(slot)
    return format_time(slot)


def _common_skipped_text(
    candidates: list[Any],
    skipped: list[tuple[str, str]],
    status_by_id: dict[str, str],
) -> str:
    """把「未排入 / 跳过 + 原因」拼成一句（两条规则共用）。"""
    titles = {entry.task_id: entry.title for entry in candidates}
    parts = []
    for tid, reason in skipped:
        title = titles.get(tid, tid)
        status = status_by_id.get(tid, "")
        verb = "未排入" if status in _NEGATIVE_STATUSES else "跳过"
        parts.append(f"{verb} {title}（{reason}）")
    return "；".join(parts)


def _entry_after(chosen: Any, candidates: list[Any]) -> Any | None:
    for index, entry in enumerate(candidates):
        if entry.task_id == chosen.task_id:
            return candidates[index + 1] if index + 1 < len(candidates) else None
    return None


# ---------------------------------------------------------------------------
# 两条内置规则：优先级键 + 决策说明 + 界面展示元数据
# ---------------------------------------------------------------------------


def _deadline_key(
    task_id: str, deadline: int, difficulty: int, slack: int, importance: int = 3
) -> tuple:
    """EDF：截止早者先；同截止时重要度高的先，再看难度，最后按 id。"""
    return (deadline, -importance, -difficulty, task_id)


def _slack_key(
    task_id: str, deadline: int, difficulty: int, slack: int, importance: int = 3
) -> tuple:
    """最小裕量：slack 小者先；同裕量看截止、重要度、难度、id。"""
    return (slack, deadline, -importance, -difficulty, task_id)


def _deadline_note(
    chosen: Any,
    candidates: list[Any],
    skipped: list[tuple[str, str]],
    status_by_id: dict[str, str],
) -> str:
    """EDF 的一步决策解释（逐字保留 v9 的文案，便于截图与文档对照）。"""
    if skipped:
        return (
            "按截止时间排序："
            + _common_skipped_text(candidates, skipped, status_by_id)
            + f"，先排 {chosen.title}（截止 {_deadline_label(chosen.deadline)}）。"
        )

    after = _entry_after(chosen, candidates)
    if after is None:
        return (
            f"按截止时间排序：就绪任务只剩 {chosen.title}"
            f"（截止 {_deadline_label(chosen.deadline)}），排入。"
        )
    if chosen.deadline != after.deadline:
        return (
            f"按截止时间排序：{chosen.title} 截止 {_deadline_label(chosen.deadline)} "
            f"早于 {after.title} {_deadline_label(after.deadline)}，先排 {chosen.title}。"
        )
    if chosen.importance != after.importance:
        return (
            f"按截止时间排序：{chosen.title} 与 {after.title} 同为 "
            f"{_deadline_label(chosen.deadline)} 截止，{chosen.title} 重要度更高"
            f"（{chosen.importance} > {after.importance}），先排 {chosen.title}。"
        )
    if chosen.difficulty != after.difficulty:
        return (
            f"按截止时间排序：{chosen.title} 与 {after.title} 同为 "
            f"{_deadline_label(chosen.deadline)} 截止，{chosen.title} 难度更高，"
            f"先排 {chosen.title}。"
        )
    return (
        f"按截止时间排序：{chosen.title} 与 {after.title} 截止、重要度、难度相同，"
        f"按 id 先排 {chosen.title}。"
    )


def _slack_note(
    chosen: Any,
    candidates: list[Any],
    skipped: list[tuple[str, str]],
    status_by_id: dict[str, str],
) -> str:
    """时间裕量规则的一步决策解释（逐字保留 v9 的文案）。"""
    if skipped:
        return (
            "按裕量排序："
            + _common_skipped_text(candidates, skipped, status_by_id)
            + f"，先排 {chosen.title}（裕量 {chosen.slack_minutes} 分）。"
        )

    after = _entry_after(chosen, candidates)
    if after is None:
        return (
            f"按裕量排序：就绪任务只剩 {chosen.title}"
            f"（裕量 {chosen.slack_minutes} 分），排入。"
        )
    if chosen.slack != after.slack:
        return (
            f"按裕量排序：{chosen.title} {chosen.slack_minutes} 分 < "
            f"{after.title} {after.slack_minutes} 分，先排 {chosen.title}。"
        )
    if chosen.deadline != after.deadline:
        return (
            f"按裕量排序：{chosen.title} 与 {after.title} 同为 "
            f"{chosen.slack_minutes} 分，{chosen.title} 截止更早"
            f"（{_deadline_label(chosen.deadline)} < {_deadline_label(after.deadline)}），"
            f"先排 {chosen.title}。"
        )
    if chosen.importance != after.importance:
        return (
            f"按裕量排序：{chosen.title} 与 {after.title} 裕量、截止都相同，"
            f"{chosen.title} 重要度更高（{chosen.importance} > {after.importance}），"
            f"先排 {chosen.title}。"
        )
    if chosen.difficulty != after.difficulty:
        return (
            f"按裕量排序：{chosen.title} 与 {after.title} 裕量、截止都相同，"
            f"{chosen.title} 难度更高，先排 {chosen.title}。"
        )
    return (
        f"按裕量排序：{chosen.title} 与 {after.title} 裕量、截止、重要度、难度都相同，"
        f"按 id 先排 {chosen.title}。"
    )


def _deadline_heap_text(entry: Any) -> str:
    return f"截止 {_deadline_clock(entry)}"


def _slack_heap_text(entry: Any) -> str:
    return f"裕 {_slack_minutes(entry)} 分"


def _deadline_candidate_text(entry: Any) -> str:
    return f"截止 {_deadline_clock(entry)} · 裕 {_slack_minutes(entry)} 分"


def _slack_candidate_text(entry: Any) -> str:
    return f"裕 {_slack_minutes(entry)} 分 · 截止 {_deadline_clock(entry)}"


_DEADLINE_PRESENTATION = RulePresentation(
    mnemonic="EDF: 先看截止",
    keyline="键 = (截止槽, −重要度, −难度, id)；同截止时重要度高先，再看难度。",
    heap_text=_deadline_heap_text,
    candidate_text=_deadline_candidate_text,
    fallback_note=lambda title: f"按截止时间排序，{title} 的截止最早且能放进当前空档，先排它。",
)

_SLACK_PRESENTATION = RulePresentation(
    mnemonic="SLACK: 先看裕量",
    keyline="键 = (裕量槽, 截止槽, −重要度, −难度, id)；同裕量同截止时重要度高先。",
    heap_text=_slack_heap_text,
    candidate_text=_slack_candidate_text,
    fallback_note=lambda title: f"按时间裕量排序，{title} 的剩余可用时间最紧，先排它。",
    heap_warn=lambda entry: _slack_minutes(entry) < 0,
)


_SPECS: dict[str, RuleSpec] = {
    "deadline": RuleSpec(
        id="deadline",
        label="截止时间优先",
        short="截止时间",
        hint="截止早的先做，同截止时重要度高先，再看难度",
        key_fn=_deadline_key,
        note_fn=_deadline_note,
        presentation=_DEADLINE_PRESENTATION,
    ),
    "slack": RuleSpec(
        id="slack",
        label="时间裕量优先",
        short="时间裕量",
        hint="裕量 = 截止前可用时间 − 剩余时长，越小越先做",
        key_fn=_slack_key,
        note_fn=_slack_note,
        presentation=_SLACK_PRESENTATION,
    ),
}

# 兼容别名：内置规则的固定快照（扩展规则请看 rule_ids() / all_rules()）。
RULES: tuple[str, ...] = tuple(_SPECS)
RULE_LABELS: dict[str, str] = {rid: spec.label for rid, spec in _SPECS.items()}


def get_rule(rule_id: str) -> RuleSpec:
    """按 id 取规则；未知规则（含不可哈希输入）抛清晰的 ValueError。"""
    try:
        return _SPECS[rule_id]
    except (KeyError, TypeError):
        choices = "、".join(_SPECS)
        raise ValueError(f"未知规则：{rule_id!r}；可用规则：{choices}") from None


def rule_ids() -> tuple[str, ...]:
    """当前已注册规则 id（内置两条在前，临时/扩展规则按注册顺序在后）。"""
    return tuple(_SPECS)


def rule_options() -> tuple[RuleOption, ...]:
    """给前端显示的 (id, label, short, hint) 选项，固定顺序。"""
    return tuple(spec.option for spec in _SPECS.values())


def all_rules() -> tuple[RuleSpec, ...]:
    return tuple(_SPECS.values())


@contextmanager
def registered_rule(spec: RuleSpec) -> Iterator[RuleSpec]:
    """在 ``with`` 块内临时注册一条规则；退出时无条件还原。

    这是规则表的唯一受支持写入口：内置规则 id 不允许被覆盖；spec 必须带
    ``key_fn``，建议同时提供 ``note_fn`` 与 ``presentation``（否则界面只给
    通用兜底文案）。块内 ``get_rule`` / ``rule_options`` / ``rule_ids`` 都能
    看到它，``Scheduler(rule=spec.id)`` 与 ``PlanSession.set_rule(spec.id)``
    直接可用；块外注册表与内置两条规则完全恢复。
    """
    if not isinstance(spec, RuleSpec):
        raise TypeError("registered_rule 只接受 RuleSpec")
    if not isinstance(spec.id, str) or not spec.id.strip():
        raise ValueError("规则 id 必须是非空字符串")
    if spec.id in _SPECS:
        raise ValueError(f"规则 id 已存在：{spec.id}")
    if not callable(spec.key_fn):
        raise TypeError("RuleSpec.key_fn 必须可调用")
    _SPECS[spec.id] = spec
    try:
        yield spec
    finally:
        if _SPECS.get(spec.id) is spec:
            _SPECS.pop(spec.id, None)


__all__ = [
    "DEFAULT_RULE", "RuleOption", "RulePresentation", "RuleSpec", "RULES", "RULE_LABELS",
    "get_rule", "rule_ids", "rule_options", "all_rules", "registered_rule",
]
