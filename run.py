#!/usr/bin/env python3
"""个人时间规划与动态重排 —— 启动入口（Minecraft 暗色像素工作台）。

正常使用（只依赖标准库 + tkinter）：

    python run.py

调试开关（不影响正常使用，汇报/截图用）：

    python run.py --state initial|meeting|slack
        initial  默认演示数据（周三 14:00，按截止时间），默认打开「堆」
        meeting  已在 now 当天插入「临时会议」16:00–17:00（周三），默认打开「链」
        slack    已插入会议并切换到「按时间裕量」，默认打开「堆」

    python run.py --tab heap|graph|chain
        覆盖启动时右栏课程知识视图的 tab（最小堆/邻接图/双向链，默认见上）。

    python run.py --screenshot PATH
        窗口稳定约 0.9 秒后，用 Pillow.ImageGrab 按窗口坐标截图保存，然后退出。
        Pillow 只在截图时局部导入；正常启动不依赖 Pillow。

    SCHED_AUTOCLOSE_MS=1500 python run.py
        启动后 1500 毫秒自动关闭窗口（无头冒烟测试）。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="个人时间规划与动态重排")
    parser.add_argument(
        "--state",
        choices=("initial", "meeting", "slack"),
        default="initial",
        help="启动时预置的演示状态",
    )
    parser.add_argument(
        "--tab",
        choices=("heap", "graph", "chain"),
        default=None,
        help="覆盖启动时右栏课程知识视图激活的 tab（最小堆/邻接图/双向链）",
    )
    parser.add_argument(
        "--screenshot",
        metavar="PATH",
        default=None,
        help="窗口稳定后截图保存并退出（需要 Pillow）",
    )
    args = parser.parse_args(argv)

    autoclose = None
    raw = os.environ.get("SCHED_AUTOCLOSE_MS")
    if raw:
        try:
            autoclose = max(1, int(raw))
        except ValueError:
            autoclose = None

    from src.app import launch

    return launch(state=args.state, screenshot=args.screenshot, autoclose_ms=autoclose, tab=args.tab)


if __name__ == "__main__":
    sys.exit(main())
