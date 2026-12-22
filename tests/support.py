"""测试公用：固定 seed 的随机场景生成 + PlanResult 全量不变量检查。

这里只放“检查器”和“随机素材”，不放具体测试用例。随机化测试用固定 seed
保证可复现；不变量检查故意写得“笨”、逐条独立断言，避免自己测自己定义的
错误答案。
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import (  # noqa: E402
    RULE_LABELS,
    WEEK_SLOTS,
    Busy,
    Task,
)
from src.scheduler import Scheduler  # noqa: E402

REQUIRED_METRIC_KEYS = (
    "total_tasks",
    "done_tasks",
    "scheduled_tasks",
    "late_tasks",
    "blocked_tasks",
    "scheduled_minutes",
    "free_minutes",
    "rule_label",
)

# busy 的 kind 只是分类标签：随机夹具混用旧枚举、中文新类别、英文任意串，
# 证明调度/时间轴对 kind 不做任何枚举假设（"free"/"task" 是 Timeline 内部保留字，
# 不作为 Busy.kind 的随机取值）。
KIND_CHOICES = (
    "class", "meeting", "rest", "completed", "custom",
    "课表", "设备检修", "外出", "医院预约", "停电", "占用-其他", "other-kind",
)


# ----------------------------------------------------------------------
# 随机素材
# ----------------------------------------------------------------------


def make_random_busy(rng: random.Random, n_blocks: int | None = None, max_len: int = 24) -> list[Busy]:
    """生成互不重叠的随机忙块（不一定覆盖满 [0, now)）。"""
    target = rng.randint(0, 10) if n_blocks is None else n_blocks
    blocks: list[Busy] = []
    attempts = 0
    while len(blocks) < target and attempts < target * 8 + 12:
        attempts += 1
        start = rng.randrange(0, WEEK_SLOTS)
        length = rng.randint(1, max_len)
        end = min(WEEK_SLOTS, start + length)
        if end <= start:
            continue
        if any(start < b.end and b.start < end for b in blocks):
            continue
        kind = rng.choice(KIND_CHOICES)
        blocks.append(
            Busy(
                id=f"busy-{len(blocks)}",
                title=f"占用{len(blocks)}",
                start=start,
                end=end,
                kind=kind,
            )
        )
    blocks.sort(key=lambda b: (b.start, b.end, b.id))
    return blocks


def make_random_tasks(rng: random.Random, now: int) -> list[Task]:
    """生成 DAG 蓝本的随机任务（依赖只指向更早生成的任务）。"""
    count = rng.randint(0, 10)
    tasks: list[Task] = []
    duration_pool = [1, 1, 2, 2, 3, 3, 4, 5, 6, 8, 10, 12, 16]
    for i in range(count):
        tid = f"t{i}"
        duration = rng.choice(duration_pool)
        if rng.random() < 0.12:
            duration = rng.randint(17, 40)
        roll = rng.random()
        if roll < 0.12:
            done = duration                       # 已完成
        elif roll < 0.40 and duration > 1:
            done = rng.randint(1, duration - 1)    # 做了一部分
        else:
            done = 0
        if now > 0 and rng.random() < 0.10:
            deadline = max(0, now - rng.randint(1, min(now, 40)))
        else:
            deadline = rng.randint(now + 1, WEEK_SLOTS)

        deps: tuple[str, ...] = ()
        if tasks and rng.random() < 0.45:
            k = rng.randint(1, min(2, len(tasks)))
            deps = tuple(sorted(rng.sample([t.id for t in tasks], k)))

        release = 0
        if rng.random() < 0.12:
            hi = min(WEEK_SLOTS, max(now, deadline))
            if hi > now:
                release = rng.randint(now, hi)
            elif now < WEEK_SLOTS:
                release = rng.randint(now, WEEK_SLOTS)
            else:
                release = now

        tasks.append(
            Task(
                id=tid,
                title=f"任务{i}",
                duration=duration,
                deadline=deadline,
                difficulty=rng.randint(1, 3),
                importance=rng.randint(1, 5),
                continuous=rng.random() < 0.4,
                deps=deps,
                done=done,
                category="study",
                release=release,
            )
        )
    return tasks


def make_random_scenario(seed: int) -> tuple[list[Task], list[Busy], int, str]:
    """固定 seed → (tasks, busy, now, rule)。"""
    rng = random.Random(seed)
    now = rng.choice([0, 24, 56, 124, 200, 350, 500, 600])
    tasks = make_random_tasks(rng, now)
    busy = make_random_busy(rng)
    rule = rng.choice(["deadline", "slack"])
    return tasks, busy, now, rule


# ----------------------------------------------------------------------
# 全量不变量检查
# ----------------------------------------------------------------------


def plan_invariants(scheduler: Scheduler, result) -> list[str]:
    """返回所有不变量违例（空列表表示通过）。

    覆盖：时间轴 validate、块越界/重叠/占忙块、deadline、连续任务、
    依赖顺序/解锁、状态与 blocks 的一致性、决策快照、指标、unscheduled。
    """
    errors: list[str] = []

    def bad(message: str) -> None:
        errors.append(message)

    tasks = list(scheduler.tasks)
    views = list(result.task_views)
    if [t.id for t in tasks] != [v.task.id for v in views]:
        return ["task_views 的顺序/数量与 scheduler.tasks 不一致"]
    if len({t.id for t in tasks}) != len(tasks):
        return ["测试场景的 task id 有重复"]
    by_view = {v.task.id: v for v in views}
    by_task = {t.id: t for t in tasks}

    if result.now != scheduler.now:
        bad("result.now != scheduler.now")
    if result.rule != scheduler.rule:
        bad("result.rule != scheduler.rule")
    if result.busy != list(scheduler.busy):
        bad("result.busy 不是本次 plan 的 busy 快照")

    timeline = scheduler.timeline
    if timeline is None:
        return errors + ["scheduler.timeline 未保存"]
    timeline_errors = timeline.validate()
    if timeline_errors:
        bad(f"timeline.validate() 非空：{timeline_errors}")

    effective_now = min(max(scheduler.now, 0), WEEK_SLOTS)

    # ---- 任务块：边界、deadline、release、与忙块/彼此不重叠 -------------
    records = [(b.task_id, b.start, b.end) for b in result.blocks]
    for block in result.blocks:
        if not (isinstance(block.start, int) and isinstance(block.end, int)):
            bad(f"块 {block.task_id} 的 start/end 不是整数")
            continue
        if block.end <= block.start:
            bad(f"块 {block.task_id} [{block.start}, {block.end}) 非正长度")
        if block.start < 0 or block.end > WEEK_SLOTS:
            bad(f"块 {block.task_id} [{block.start}, {block.end}) 越出一周")
        if block.start < effective_now:
            bad(f"块 {block.task_id} 排在 now 之前：{block.start} < {effective_now}")
        view = by_view.get(block.task_id)
        if view is None:
            bad(f"块引用了未知任务 {block.task_id}")
            continue
        task = view.task
        if block.end > task.deadline:
            bad(f"块 {block.task_id} 越过 deadline：{block.end} > {task.deadline}")
        if block.start < task.release:
            bad(f"块 {block.task_id} 早于 release：{block.start} < {task.release}")
        if block.title != task.title:
            bad(f"块 {block.task_id} 的 title 与 Task 不一致")
        if block.color_key != task.id:
            bad(f"块 {block.task_id} 的 color_key 约定应为 task.id")
        if (block.start, block.end) not in view.blocks:
            bad(f"块 {block.task_id} [{block.start}, {block.end}) 不在 TaskView.blocks")
        for busy in result.busy:
            if block.start < busy.end and busy.start < block.end:
                bad(
                    f"块 {block.task_id} [{block.start}, {block.end}) 与忙块 "
                    f"{busy.id} [{busy.start}, {busy.end}) 重叠"
                )

    ordered_blocks = sorted(result.blocks, key=lambda b: (b.start, b.end))
    for left, right in zip(ordered_blocks, ordered_blocks[1:]):
        if right.start < left.end:
            bad(f"任务块重叠：{left.task_id} 与 {right.task_id}（槽 {right.start}）")
    if [b.start for b in result.blocks] != sorted(b.start for b in result.blocks):
        bad("result.blocks 未按时间升序（后续决策快照会失真）")
    if sorted(timeline.task_blocks()) != sorted(records):
        bad("timeline.task_blocks() 与 result.blocks 不一致")

    # ---- 每个 TaskView 的状态语义 ---------------------------------------
    flat_view_blocks: list[tuple[str, int, int]] = []
    allowed_status = {"done", "scheduled", "partial", "blocked", "late", "pending"}
    for view in views:
        task = view.task
        status = view.status
        if status not in allowed_status:
            bad(f"{task.id} 未知状态 {status}")
        blocks = list(view.blocks)
        if blocks != sorted(blocks):
            bad(f"{task.id} 的 blocks 未按时间升序")
        if any(a >= b for a, b in blocks):
            bad(f"{task.id} 有空/负长度块")
        if sum(b - a for a, b in blocks) != view.placed_slots:
            bad(f"{task.id} placed_slots != sum(blocks)")
        flat_view_blocks.extend((task.id, a, b) for a, b in blocks)

        if task.is_done:
            if status != "done" or view.placed_slots != 0 or blocks:
                bad(f"{task.id} 已完成但状态/块不对：{status}, {blocks}")
            if view.reason:
                bad(f"{task.id} done 应无 reason")
        elif status == "done":
            bad(f"{task.id} 未完成却标 done")

        if status == "scheduled":
            if view.placed_slots != task.remaining:
                bad(f"{task.id} scheduled 但 placed_slots != remaining")
            if not blocks:
                bad(f"{task.id} scheduled 但没有块")
            if view.reason:
                bad(f"{task.id} scheduled 的 reason 应为空")
        elif status == "partial":
            if not (0 < view.placed_slots < task.remaining):
                bad(f"{task.id} partial 的 placed_slots 不在 (0, remaining)")
            if not blocks:
                bad(f"{task.id} partial 但没有块")
            if not view.reason.strip():
                bad(f"{task.id} partial 缺 reason")
        elif status == "late":
            if blocks or view.placed_slots != 0:
                bad(f"{task.id} late 不应有已排块/placed_slots")
            if not view.reason.strip():
                bad(f"{task.id} late 缺 reason")
        elif status == "blocked":
            if blocks or view.placed_slots != 0:
                bad(f"{task.id} blocked 不应有已排块")
            if not view.reason.strip():
                bad(f"{task.id} blocked 缺 reason")
            if "循环依赖" not in view.reason and "前置任务无法排入" not in view.reason:
                bad(f"{task.id} blocked 的 reason 用词异常：{view.reason!r}")
        elif status == "pending":
            bad(f"{task.id} 在 plan() 结束后仍为 pending")
        if status in ("done", "scheduled") and view.reason:
            bad(f"{task.id} {status} 的 reason 应为空")
        if task.continuous and status in ("scheduled", "partial"):
            if len(blocks) != 1:
                bad(f"{task.id} 连续任务被拆成了 {len(blocks)} 块")
            if view.placed_slots != task.remaining:
                bad(f"{task.id} 连续任务没有一次做完")
        for a, b in blocks:
            if b > task.deadline:
                bad(f"{task.id} 的块越过 deadline：{b} > {task.deadline}")

    if sorted(flat_view_blocks) != sorted(records):
        bad("所有 TaskView.blocks 的并集与 result.blocks 不一致")

    # ---- 依赖顺序：前置完成后才能排入 ------------------------------------
    for view in views:
        task = view.task
        if task.is_done:
            continue
        for dep in task.deps:
            dep_view = by_view.get(dep)
            if dep_view is None:
                if view.blocks:
                    bad(f"{task.id} 的前置 {dep} 不存在却已排入")
                continue
            if dep_view.status not in ("done", "scheduled"):
                if view.blocks:
                    bad(
                        f"{task.id} 已排入，但前置 {dep} 状态为 {dep_view.status}"
                    )
                continue
            if view.blocks and dep_view.status == "scheduled":
                dep_end = max(b for _, b in dep_view.blocks)
                first = min(a for a, _ in view.blocks)
                if first < dep_end:
                    bad(
                        f"{task.id} 在 {first} 开始，早于前置 {dep} 完成 {dep_end}"
                    )
            if view.blocks and dep_view.status == "done":
                # done 是计划开始前就完成的工作，无计划内块；只需已满足。
                pass

    # ---- Decision 快照 ---------------------------------------------------
    decision_records: list[tuple[str, int, int]] = []
    previous_at = -1
    record_set = set(records)
    for index, decision in enumerate(result.decisions):
        if decision.rule != result.rule:
            bad(f"decision[{index}].rule 与 result.rule 不一致")
        if len(decision.placed) != 2 or len(decision.gap) != 2:
            bad(f"decision[{index}] 的 placed/gap 不是二元组")
            continue
        a, b = decision.placed
        ga, gb = decision.gap
        if not (a < b and 0 <= a and b <= WEEK_SLOTS):
            bad(f"decision[{index}] placed 非法：{decision.placed}")
        if not (ga <= a and b <= gb):
            bad(f"decision[{index}] placed 不在 gap 内")
        if decision.at != a:
            bad(f"decision[{index}].at 应等于 placed[0]")
        if decision.at <= previous_at:
            bad(f"decision[{index}] 的 at 未严格递增")
        previous_at = decision.at
        if (decision.chosen_task_id, a, b) not in record_set:
            bad(f"decision[{index}] 的放置不在 result.blocks 中")
        decision_records.append((decision.chosen_task_id, a, b))
        view = by_view.get(decision.chosen_task_id)
        if view is None:
            bad(f"decision[{index}] 选中未知任务")
        elif decision.chosen_title != view.task.title:
            bad(f"decision[{index}].chosen_title 与 Task.title 不一致")
        if not str(decision.note).strip():
            bad(f"decision[{index}] 缺 note")
        candidate_ids = [e.task_id for e in decision.candidates]
        if len(set(candidate_ids)) != len(candidate_ids):
            bad(f"decision[{index}] candidates 有重复")
        if decision.chosen_task_id not in candidate_ids:
            bad(f"decision[{index}] 的 chosen 不在 candidates 中")
        if [e.key for e in decision.candidates] != sorted(e.key for e in decision.candidates):
            bad(f"decision[{index}] candidates 未按 key 升序")
        heap_ids = [e.task_id for e in decision.heap_before]
        if sorted(heap_ids) != sorted(candidate_ids):
            bad(f"decision[{index}] heap_before 与 candidates 元素不一致")
        if [e.task_id for e in decision.candidates] != [
            e.task_id for e in sorted(decision.heap_before, key=lambda e: (e.key, e.task_id))
        ]:
            bad(f"decision[{index}] candidates 不等于 heap_before 按键排序")
        for i in range(1, len(decision.heap_before)):
            parent = (i - 1) // 2
            child_entry = decision.heap_before[i]
            parent_entry = decision.heap_before[parent]
            if (parent_entry.key, parent_entry.task_id) > (
                child_entry.key,
                child_entry.task_id,
            ):
                bad(f"decision[{index}] heap_before 不满足最小堆性质（i={i}）")
        for entry in decision.heap_before:
            for field_name in ("task_id", "title", "key", "slack", "deadline", "difficulty"):
                if not hasattr(entry, field_name):
                    bad(f"HeapEntry 缺字段 {field_name}")
            if isinstance(entry.key, tuple) and len(entry.key) == 0:
                bad("HeapEntry.key 为空元组")
        for skipped_id, _ in getattr(decision, "skipped", []) or []:
            if skipped_id not in candidate_ids:
                bad(f"decision[{index}].skipped 含非候选 {skipped_id}")

    if decision_records != records:
        bad("decisions 的 (task_id, start, end) 序列与 result.blocks 不一致")

    # ---- metrics / unscheduled ------------------------------------------
    metrics = result.metrics
    for key in REQUIRED_METRIC_KEYS:
        if key not in metrics:
            bad(f"metrics 缺 {key}")
    count = lambda st: sum(1 for v in views if v.status == st)
    expected_unscheduled = [
        v.task.id for v in views if v.status not in ("done", "scheduled")
    ]
    if [v.task.id for v in result.unscheduled] != expected_unscheduled:
        bad("result.unscheduled 与 task_views 中未完成/未排状态不一致")
    if metrics.get("total_tasks") != len(views):
        bad("metrics.total_tasks 不一致")
    if metrics.get("done_tasks") != count("done"):
        bad("metrics.done_tasks 不一致")
    if metrics.get("scheduled_tasks") != count("scheduled"):
        bad("metrics.scheduled_tasks 不一致")
    if metrics.get("late_tasks") != count("late"):
        bad("metrics.late_tasks 不一致")
    if metrics.get("blocked_tasks") != count("blocked"):
        bad("metrics.blocked_tasks 不一致")
    if metrics.get("scheduled_minutes") != sum(b - a for _, a, b in records) * 15:
        bad("metrics.scheduled_minutes != 所有块分钟数")
    if metrics.get("free_minutes") != timeline.free_slots(effective_now, WEEK_SLOTS) * 15:
        bad("metrics.free_minutes != 从 now 到周末的空闲分钟数")
    if metrics.get("rule_label") != RULE_LABELS.get(result.rule):
        bad("metrics.rule_label 不一致")
    if "partial_tasks" in metrics and metrics["partial_tasks"] != count("partial"):
        bad("metrics.partial_tasks 不一致")
    if "pending_tasks" in metrics and metrics["pending_tasks"] != count("pending"):
        bad("metrics.pending_tasks 不一致")
    if "unscheduled_tasks" in metrics and metrics["unscheduled_tasks"] != len(result.unscheduled):
        bad("metrics.unscheduled_tasks 不一致")

    if not isinstance(result.warnings, list):
        bad("warnings 不是 list")
    else:
        for warning in result.warnings:
            if not isinstance(warning, str):
                bad("warnings 含非字符串")
    return errors
