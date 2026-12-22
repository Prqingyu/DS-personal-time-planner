"""个人时间规划与动态重排 · 演示数据加载器。

``data/demo_week.json`` 的结构::

    {
      "now": "Mon 14:00",
      "tasks": [ {id, title, duration, deadline, difficulty,
                  continuous, deps, done, category}, ... ],
      "busy":  [ {id, title, start, end, kind}, ... ]
    }

**单位说明（重要）**：JSON 里的 ``duration`` 与 ``done`` 按“分钟”书写
（契约演示表：遥感报告 120 分钟、英语练习 30 分钟、整理数据 done=15 分钟），
``make_scheduler`` 会先校验它能被 15 整除再除以 15 转成槽。其余时间字段
（``now``、``deadline``、``start``、``end``）是 ``"Mon 14:00"`` 形式的字符串，
用 ``models.parse_time`` 转成槽号。生成的 ``Task.duration/done/deadline`` 等
一律是槽，与调度器契约一致。

``make_scheduler`` 每次都重新读文件并重新构造对象，返回全新的 Scheduler
（干净的时间轴、任务与忙块）；界面“载入示例”重新调用即可。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    Busy,
    Task,
    minutes_to_slots,
    parse_time,
)
from .scheduler import Scheduler

#: 演示数据文件的绝对路径（按当前文件位置计算，不写死用户目录）。
DATA_PATH: Path = Path(__file__).resolve().parents[1] / "data" / "demo_week.json"


def _to_slot(value: Any) -> int:
    """把 JSON 中的时间值转成槽号：支持 "Mon 14:00" 字符串或已经是整数槽。"""
    if isinstance(value, str):
        return parse_time(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise TypeError(f"时间值应为 'Day HH:MM' 字符串或整数槽：{value!r}")


def _to_slots_from_minutes(value: Any, field_name: str) -> int:
    """duration/done 在 JSON 里是分钟；必须能被 15 整除并转成槽。"""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{field_name} 应为整数分钟：{value!r}")
    try:
        return minutes_to_slots(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} 必须是 15 分钟的整数倍：{value!r}") from exc


def _to_bool(value: Any, field_name: str) -> bool:
    """JSON 的连续开关只接受真正的 bool；不接受 ``"false"`` / ``1`` 之类。"""
    if not isinstance(value, bool):
        raise TypeError(f"{field_name} 必须是 JSON 布尔值 true/false：{value!r}")
    return value


def load_data(path: str | Path | None = None) -> dict[str, Any]:
    """读取演示 JSON（返回原始 dict，不修改）。默认读 DATA_PATH。"""
    target = Path(path) if path is not None else DATA_PATH
    with target.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def make_scheduler(path: str | Path | None = None, rule: str = "deadline") -> Scheduler:
    """读取数据并构造一个全新的 Scheduler。

    :param path: 可选 JSON 路径；None 使用包内的 DATA_PATH。
    :param rule: "deadline"（截止时间优先）或 "slack"（时间裕量优先）。
    """
    raw = load_data(path)

    tasks: list[Task] = []
    for item in raw.get("tasks", []):
        tasks.append(
            Task(
                id=item["id"],
                title=item["title"],
                duration=_to_slots_from_minutes(item["duration"], "duration"),
                deadline=_to_slot(item["deadline"]),
                difficulty=item.get("difficulty", 1),
                importance=item.get("importance", 3),
                continuous=_to_bool(item.get("continuous", False), "continuous"),
                deps=tuple(item.get("deps", [])),
                done=_to_slots_from_minutes(item.get("done", 0), "done"),
                category=item.get("category", ""),
                release=_to_slot(item["release"]) if "release" in item else 0,
            )
        )

    busy: list[Busy] = []
    for index, item in enumerate(raw.get("busy", [])):
        busy.append(
            Busy(
                id=item.get("id", f"busy-{index + 1}"),
                title=item["title"],
                start=_to_slot(item["start"]),
                end=_to_slot(item["end"]),
                kind=item.get("kind", "custom"),
            )
        )

    now = _to_slot(raw.get("now", "Mon 00:00"))
    return Scheduler(tasks=tasks, busy=busy, now=now, rule=rule)


__all__ = ["DATA_PATH", "load_data", "make_scheduler"]
