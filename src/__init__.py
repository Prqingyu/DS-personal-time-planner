"""个人时间规划与动态重排（核心包）。

模块划分：
    models      时间换算与数据类（Task / Busy / PlanBlock / TaskView …）
    timeline    双向链表时间轴
    graph       邻接表依赖图、Kahn 拓扑排序与 SCC 环识别
    heap        索引二叉最小堆
    scheduler   贪心调度、动态重排与诊断
    demo_data   演示 JSON 加载 → Scheduler
    rules       优先级规则注册表（RuleSpec / RulePresentation / registered_rule）
    session     后端服务门面（PlanSession / SessionSnapshot，供界面只依赖它）

对外的最短用法::

    from src.session import PlanSession
    snapshot = PlanSession().snapshot()
    # 核心测试/工具仍可直接使用 make_scheduler(path=None, rule="deadline")
"""

from .graph import DependencyGraph
from .heap import IndexedMinHeap
from .models import (
    Busy,
    Decision,
    HeapEntry,
    PlanBlock,
    PlanResult,
    Task,
    TaskView,
    format_clock,
    format_time,
    parse_time,
    slot_to_label_cn,
)
from .rules import (
    DEFAULT_RULE,
    RuleOption,
    RulePresentation,
    RuleSpec,
    get_rule,
    registered_rule,
    rule_options,
)
from .scheduler import Scheduler
from .timeline import Node, Timeline

__all__ = [
    "Task", "Busy", "PlanBlock", "TaskView", "HeapEntry", "Decision",
    "PlanResult", "Timeline", "Node", "DependencyGraph", "IndexedMinHeap",
    "Scheduler", "format_time", "format_clock", "parse_time", "slot_to_label_cn",
    "DEFAULT_RULE", "RuleOption", "RulePresentation", "RuleSpec", "get_rule",
    "registered_rule", "rule_options",
]
