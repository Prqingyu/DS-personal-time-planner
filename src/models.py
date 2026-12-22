"""个人时间规划与动态重排 · 数据模型与时间换算。

约定（与 DESIGN_SPEC 一致）：
* 一周从周一 00:00 起，共 7 天；每天 96 个 15 分钟槽，一周 672 槽。
* ``Task.duration`` / ``Task.done`` / ``Task.deadline`` 以及
  ``PlanBlock.start/end``、``TaskView.blocks``、``HeapEntry.slack``、
  ``Decision.at/gap/placed`` 全部使用 **槽**（int）；界面显示时再换成 HH:MM。
* 演示 JSON 里的 ``duration`` / ``done`` 按“分钟”书写（例如报告 120 分钟），
  由 ``demo_data.make_scheduler`` 除以 15 转成槽，避免把 120 槽误当成 120 分钟。

该模块是纯数据层：不依赖 tkinter、session（接口层）或任何第三方库。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .rules import DEFAULT_RULE, RULES, RULE_LABELS

# ---------------------------------------------------------------------------
# 时间常量与换算
# ---------------------------------------------------------------------------

MINUTES_PER_SLOT = 15
SLOTS_PER_HOUR = 60 // MINUTES_PER_SLOT          # 4
SLOTS_PER_DAY = 24 * SLOTS_PER_HOUR              # 96
DAYS_PER_WEEK = 7
WEEK_SLOTS = DAYS_PER_WEEK * SLOTS_PER_DAY       # 672

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DAY_NAMES_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

# Busy.kind 只是分类标签（任意非空字符串），但 free/task 是 Timeline 内部段类型。
# RULES / RULE_LABELS 是从 rules 注册表派生的兼容别名，不在这里另写映射。
VIEW_STATUSES = ("done", "scheduled", "partial", "blocked", "late", "pending")
RESERVED_BUSY_KINDS = ("free", "task")

_DAY_ALIASES: dict[str, int] = {}
for _i, (_en, _cn) in enumerate(zip(DAY_NAMES, DAY_NAMES_CN)):
    _DAY_ALIASES[_en.lower()] = _i
    _DAY_ALIASES[_en.lower() + "day"] = _i
    _DAY_ALIASES[_cn] = _i
    _DAY_ALIASES["星期" + _cn[1:]] = _i
    _DAY_ALIASES["周" + _cn[1:]] = _i
_DAY_ALIASES.update({"周天": 6, "星期天": 6})


def format_time(slot: int) -> str:
    """槽号 → 当天钟点 ``HH:MM``（56 → ``14:00``，168 → ``18:00``）。

    界面统一使用这个函数显示钟点；跨天时请配合 ``slot_to_day`` /
    ``slot_to_label`` 显示星期。只有一周终点槽 672 特判为 ``24:00``，
    表示“周日结束”；其它整日边界（如 96）显示 ``00:00``。
    """
    if not isinstance(slot, int) or isinstance(slot, bool):
        raise TypeError("slot 必须是整数槽")
    if slot < 0:
        raise ValueError("slot 不能为负数")
    if slot == WEEK_SLOTS:
        return "24:00"
    return format_clock(slot)


# 常见别名，方便界面/测试按语义调用。
slot_to_hhmm = format_time


def format_clock(slot: int) -> str:
    """槽号 → 当天的钟点 HH:MM（每 96 槽回到 00:00，不显示星期）。

    ``format_time`` 在它之外只多做一件事：把一周终点 672 显示成 24:00。
    界面画“某一天的 07:00–23:00 轴”时用这个。
    """
    if not isinstance(slot, int) or isinstance(slot, bool):
        raise TypeError("slot 必须是整数槽")
    if slot < 0:
        raise ValueError("slot 不能为负数")
    minutes = (slot % SLOTS_PER_DAY) * MINUTES_PER_SLOT
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_time(text: str) -> int:
    """``"Mon 14:00"`` → 槽号（56）；支持 Mon/Monday/周一/星期一 等写法。

    支持 ``"Sun 24:00"`` 表示 672，即一周结束的边界；分钟必须是 15 的整数倍。
    """
    if not isinstance(text, str):
        raise TypeError("时间必须是字符串，例如 'Mon 14:00'")
    parts = text.strip().split()
    if len(parts) != 2:
        raise ValueError(f"时间格式应为 'Day HH:MM'：{text!r}")
    day_token, clock = parts
    day = _DAY_ALIASES.get(day_token.lower())
    if day is None:
        day = _DAY_ALIASES.get(day_token)
    if day is None:
        raise ValueError(f"无法识别的星期：{day_token!r}")
    if ":" not in clock:
        raise ValueError(f"钟点格式应为 HH:MM：{clock!r}")
    hh_text, mm_text = clock.split(":", 1)
    try:
        hours, minutes = int(hh_text), int(mm_text)
    except ValueError as exc:  # 非数字
        raise ValueError(f"钟点格式应为 HH:MM：{clock!r}") from exc
    if hours == 24 and minutes == 0:
        slot = (day + 1) * SLOTS_PER_DAY
    else:
        if not (0 <= hours < 24 and 0 <= minutes < 60):
            raise ValueError(f"钟点超出范围：{clock!r}")
        if minutes % MINUTES_PER_SLOT != 0:
            raise ValueError(f"时间必须对齐到 15 分钟槽：{clock!r}")
        slot = day * SLOTS_PER_DAY + hours * SLOTS_PER_HOUR + minutes // MINUTES_PER_SLOT
    if not (0 <= slot <= WEEK_SLOTS):
        raise ValueError(f"时间超出一周范围：{text!r}")
    return slot


time_to_slot = parse_time


def slot_to_day(slot: int) -> int:
    """槽号所在星期：0=周一 … 6=周日；槽 672 视为周日 24:00。"""
    if not (0 <= slot <= WEEK_SLOTS):
        raise ValueError("slot 超出一周范围")
    return min(slot // SLOTS_PER_DAY, DAYS_PER_WEEK - 1)


def slot_to_day_name(slot: int) -> str:
    return DAY_NAMES[slot_to_day(slot)]


def slot_to_label(slot: int) -> str:
    """槽号 → ``"Mon 14:00"``（与 parse_time 互逆；672 → ``"Sun 24:00"``）。"""
    if not (0 <= slot <= WEEK_SLOTS):
        raise ValueError("slot 超出一周范围")
    if slot == WEEK_SLOTS:
        return "Sun 24:00"
    return f"{slot_to_day_name(slot)} {format_clock(slot)}"


def slot_to_label_cn(slot: int) -> str:
    """槽号 → 中文界面标签 ``"周一 14:00"``（672 → ``"周日 24:00"``）。"""
    if not (0 <= slot <= WEEK_SLOTS):
        raise ValueError("slot 超出一周范围")
    if slot == WEEK_SLOTS:
        return "周日 24:00"
    return f"{DAY_NAMES_CN[slot_to_day(slot)]} {format_clock(slot)}"


# 旧名/别名，表达“时段标签”的含义。
format_slot = format_time
slotLabel = slot_to_label


def slots_to_minutes(slots: int) -> int:
    """槽数 → 分钟数（25 槽 → 375 分钟）。"""
    return int(slots) * MINUTES_PER_SLOT


def minutes_to_slots(minutes: int) -> int:
    """分钟数 → 槽数；必须是非负的 15 分钟整数倍（120 → 8）。"""
    if not isinstance(minutes, int) or isinstance(minutes, bool):
        raise TypeError("minutes 必须是整数")
    if minutes < 0:
        raise ValueError("分钟数不能为负数")
    if minutes % MINUTES_PER_SLOT != 0:
        raise ValueError(f"分钟数必须是 15 的整数倍：{minutes}")
    return minutes // MINUTES_PER_SLOT


def format_duration(slots: int) -> str:
    """把槽数写成人话时长：8 → ``2 小时``，3 → ``45 分钟``，5 → ``1 小时 15 分钟``。"""
    minutes = slots_to_minutes(slots)
    if minutes < 60:
        return f"{minutes} 分钟"
    hours, rest = divmod(minutes, 60)
    if rest == 0:
        return f"{hours} 小时"
    return f"{hours} 小时 {rest} 分钟"


def is_reserved_busy_kind(kind: object) -> bool:
    """``free`` / ``task`` 是 Timeline 内部段类型，不能作为占用类别（忽略大小写/首尾空白）。"""
    return isinstance(kind, str) and kind.strip().casefold() in RESERVED_BUSY_KINDS


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------


@dataclass
class Task:
    """待办任务。

    ``duration`` 与 ``done`` 是**槽**（不是分钟！）；``done >= duration`` 即已完成。
    ``deps`` 中的 id 表示当前任务的前置任务。``release`` 是可选的最早开始槽
    （DESIGN_SPEC 6.1 提到 ``max(pos, task.release)``，字段表未列出，这里补为
    末位默认值 0；不填写时行为与契约完全一致）。
    ``importance`` 是用户给的重要度（1–5，5 最重要，默认 3），只作规则打平
    时的次序；``difficulty`` 仍只在重要度也相同时才比较。
    """

    id: str
    title: str
    duration: int
    deadline: int
    difficulty: int = 1
    importance: int = 3
    continuous: bool = False
    deps: tuple[str, ...] = ()
    done: int = 0
    category: str = ""
    release: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("任务 id 必须是非空字符串")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("任务标题必须是非空字符串")
        if not isinstance(self.duration, int) or isinstance(self.duration, bool):
            raise TypeError("duration 必须是整数槽")
        if self.duration <= 0:
            raise ValueError("duration 必须大于 0 槽")
        if not isinstance(self.deadline, int) or isinstance(self.deadline, bool):
            raise TypeError("deadline 必须是整数槽")
        if not isinstance(self.difficulty, int) or isinstance(self.difficulty, bool):
            raise TypeError("difficulty 必须是整数 1、2、3")
        if self.difficulty not in (1, 2, 3):
            raise ValueError("difficulty 只能是 1、2、3")
        if not isinstance(self.importance, int) or isinstance(self.importance, bool):
            raise TypeError("importance 必须是整数 1–5")
        if self.importance not in (1, 2, 3, 4, 5):
            raise ValueError("importance 只能是 1、2、3、4、5")
        if not isinstance(self.done, int) or isinstance(self.done, bool):
            raise TypeError("done 必须是整数槽")
        if self.done < 0:
            raise ValueError("done 不能为负数")
        if not isinstance(self.release, int) or isinstance(self.release, bool):
            raise TypeError("release 必须是整数槽")
        if self.release < 0:
            raise ValueError("release 不能为负数")
        if not isinstance(self.continuous, bool):
            raise TypeError("continuous 必须是 bool")
        # 允许调用方传列表，但内部统一成按首次出现去重的 tuple；
        # 重复声明同一个前置不改变约束，图/调度/界面统一用这一份口径。
        self.deps = tuple(dict.fromkeys(self.deps)) if self.deps is not None else ()
        if any(not isinstance(d, str) for d in self.deps):
            raise TypeError("deps 必须是任务 id 字符串的序列")
        if not isinstance(self.category, str):
            raise TypeError("category 必须是字符串")

    @property
    def remaining(self) -> int:
        """尚未完成的槽数；已完成或超额完成时为 0。"""
        return max(0, self.duration - self.done)

    @property
    def is_done(self) -> bool:
        return self.done >= self.duration

    @property
    def done_ratio(self) -> float:
        """完成比例（0.0–1.0），只供界面画进度条。"""
        return min(1.0, max(0.0, self.done / self.duration))


@dataclass
class Busy:
    """固定忙碌块：课表、会议、设备检修、外出、休息等任意占用（左闭右开）。

    ``kind`` 只是分类标签（任意非空字符串，中英文均可；但 ``"free"`` / ``"task"``
    是 Timeline 内部段类型，不能作为占用类别），调度与时间轴对其他占用
    一视同仁。
    """

    id: str
    title: str
    start: int
    end: int
    kind: str = "custom"

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("Busy.id 必须是非空字符串")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("Busy.title 必须是非空字符串")
        if not isinstance(self.kind, str) or not self.kind.strip():
            raise ValueError("Busy.kind 必须是非空字符串（不能为空/纯空白/非字符串）")
        if is_reserved_busy_kind(self.kind):
            raise ValueError(
                "Busy.kind 不能使用时间轴内部保留字 'free'/'task'："
                "这两个名称保留给时间轴内部，不能作为占用类别"
            )
        if (
            not isinstance(self.start, int)
            or isinstance(self.start, bool)
            or not isinstance(self.end, int)
            or isinstance(self.end, bool)
        ):
            raise TypeError("Busy.start/end 必须是整数槽")
        if self.end <= self.start:
            raise ValueError("忙块必须满足 start < end")

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def minutes(self) -> int:
        return self.length * MINUTES_PER_SLOT


@dataclass
class PlanBlock:
    """最终时间轴上的一个任务块（左闭右开，[start, end) 槽）。"""

    task_id: str
    title: str
    start: int
    end: int
    color_key: str

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def minutes(self) -> int:
        return self.length * MINUTES_PER_SLOT

    @property
    def start_label(self) -> str:
        return format_time(self.start)

    @property
    def end_label(self) -> str:
        return format_time(self.end)


@dataclass
class TaskView:
    """任务在本次计划中的最终展示信息。

    ``placed_slots`` 特指**本次 plan() 新排入**的槽数，恒等于 ``sum(blocks)``；
    已完成的旧进度记录在 ``task.done`` 里，status="done" 时 ``blocks`` 为空。
    """

    task: Task
    status: str = "pending"          # done | scheduled | partial | blocked | late | pending
    placed_slots: int = 0
    reason: str = ""                 # 人话原因；scheduled / done 时为空
    blocks: list[tuple[int, int]] = field(default_factory=list)

    @property
    def task_id(self) -> str:
        return self.task.id

    @property
    def placed_minutes(self) -> int:
        return self.placed_slots * MINUTES_PER_SLOT

    @property
    def completed_slots(self) -> int:
        """历史 done + 本次新排（封顶 duration），便于界面显示 x/y。"""
        return min(self.task.duration, self.task.done + self.placed_slots)


@dataclass(frozen=True)
class HeapEntry:
    """就绪堆中的一个候选任务（用于记录决策现场与界面画堆）。

    ``slack`` / ``deadline`` 是槽；界面显示裕量分钟用 ``slack_minutes``。
    """

    task_id: str
    title: str
    key: tuple
    slack: int
    deadline: int
    difficulty: int
    importance: int = 3

    @property
    def slack_minutes(self) -> int:
        return self.slack * MINUTES_PER_SLOT

    @property
    def deadline_label(self) -> str:
        if 0 <= self.deadline <= WEEK_SLOTS:
            return slot_to_label(self.deadline)
        return format_time(self.deadline)

    @property
    def deadline_clock(self) -> str:
        return format_clock(self.deadline)

    @property
    def deadline_label_cn(self) -> str:
        if 0 <= self.deadline <= WEEK_SLOTS:
            return slot_to_label_cn(self.deadline)
        return format_time(self.deadline)


@dataclass
class Decision:
    """一次放置决策的完整现场。

    算法先在 ``at`` 处按优先级扫描 ``candidates``，把不可能按时完成的候选剔除，
    再跳过“当前空档放不下、以后还有机会”的候选，选出 ``chosen_task_id``，
    放入 ``placed``。``heap_before`` 是当时堆数组顺序（界面据此画完全二叉树），
    ``candidates`` 是按堆键升序的全部就绪候选。``skipped`` 是扩展字段：本步因
    空档不足被跳过/判 late 的 (task_id, 原因)，供解释卡展示。
    """

    at: int
    rule: str
    chosen_task_id: str
    chosen_title: str
    gap: tuple[int, int]
    placed: tuple[int, int]
    heap_before: list[HeapEntry]
    candidates: list[HeapEntry]
    note: str
    skipped: list[tuple[str, str]] = field(default_factory=list)

    @property
    def chosen_slack(self) -> int:
        for entry in self.candidates:
            if entry.task_id == self.chosen_task_id:
                return entry.slack
        return 0


@dataclass
class PlanResult:
    """一次 plan() 的不可变式快照（调用方只读）。"""

    rule: str
    now: int
    blocks: list[PlanBlock]
    task_views: list[TaskView]
    decisions: list[Decision]
    unscheduled: list[TaskView]
    metrics: dict
    warnings: list[str]
    busy: list[Busy]

    def views_by_id(self) -> dict[str, TaskView]:
        """返回 id → TaskView（只读辅助；UI 可用）。"""
        return {view.task_id: view for view in self.task_views}

    def view_of(self, task_id: str) -> TaskView | None:
        for view in self.task_views:
            if view.task_id == task_id:
                return view
        return None


__all__ = [
    "MINUTES_PER_SLOT", "SLOTS_PER_HOUR", "SLOTS_PER_DAY", "DAYS_PER_WEEK",
    "WEEK_SLOTS", "DAY_NAMES", "DAY_NAMES_CN", "RULES", "RULE_LABELS",
    "DEFAULT_RULE", "VIEW_STATUSES", "format_time", "format_clock", "slot_to_hhmm",
    "RESERVED_BUSY_KINDS", "is_reserved_busy_kind",
    "parse_time",
    "time_to_slot", "slot_to_day", "slot_to_day_name", "slot_to_label",
    "slot_to_label_cn",
    "format_slot", "slots_to_minutes", "minutes_to_slots", "format_duration",
    "Task", "Busy", "PlanBlock", "TaskView", "HeapEntry", "Decision", "PlanResult",
]
