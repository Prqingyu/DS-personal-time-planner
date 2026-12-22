"""分层约束（AST 静态检查）：界面只经 session 访问后端；core 不依赖界面/IO。"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 算法/数据/展示后端模块（UI 不应直接 import 其中任何一个）。
CORE_MODULES = ("models", "timeline", "graph", "heap", "scheduler", "rules", "demo_data")
#: 纯核心（不含读 JSON 的 demo_data），不得读演示数据文件。
PURE_CORE = ("models", "timeline", "graph", "heap", "scheduler", "rules")
#: 不得 import tkinter 的模块（界面才配 tkinter）。
NON_GUI_MODULES = CORE_MODULES + ("session",)


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _imports(tree: ast.Module) -> list[tuple[int, str]]:
    """返回 (level, module_path) 列表；level=0 为绝对 import。"""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((0, alias.name))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                if module:
                    found.append((node.level, module))
                else:
                    for alias in node.names:
                        found.append((node.level, alias.name))
            else:
                found.append((0, module))
                # `from src import models` 这种写法也算直接拿到 src.models。
                if module == "src":
                    for alias in node.names:
                        found.append((0, f"src.{alias.name}"))
    return found


def _backend_target(path: str) -> str | None:
    parts = path.split(".")
    if parts and parts[0] == "src":
        parts = parts[1:]
    if not parts:
        return None
    root = parts[0]
    if root == "session" or root in CORE_MODULES:
        return root
    return None


def _is_tkinter(path: str) -> bool:
    return path == "tkinter" or path.startswith("tkinter.")


class AppLayeringTests(unittest.TestCase):
    def test_app_only_reaches_backend_via_session(self):
        app_path = SRC / "app.py"
        self.assertTrue(app_path.is_file(), "src/app.py 不存在")
        violations: list[str] = []
        for level, path in _imports(_parse(app_path)):
            if level == 0:
                target = _backend_target(path)
                if target is not None and target != "session":
                    violations.append(f"绝对 import 了后端 {path!r}")
                # 绝对 session（src.session）也算只经 session；标准库/tkinter 放行。
            else:
                # 相对 import 只允许 .session（及其 from . import session 写法）。
                if path != "session":
                    violations.append(f"相对 import .{path} 绕过了 session")
        self.assertEqual(violations, [], "app.py 只允许通过 .session 访问后端：\n" + "\n".join(violations))

    def test_app_no_core_helper_names_imported(self):
        # 即使 import 形式千变万化，也不能出现这些模块名作为 import 目标。
        app_path = SRC / "app.py"
        source = app_path.read_text(encoding="utf-8")
        tree = _parse(app_path)
        for level, path in _imports(tree):
            if level == 0:
                parts = path.split(".")
                root = parts[1] if parts[0] == "src" and len(parts) > 1 else parts[0]
            else:
                root = path.split(".")[0]
            self.assertNotIn(root, CORE_MODULES, f"app.py 不得 import {path!r}")
        # 不应在 app.py 里手写 make_scheduler 包装或构造核心类来绕过 import 检查。
        for forbidden_call in ("make_scheduler(", "DependencyGraph(", "Scheduler("):
            self.assertNotIn(forbidden_call, source, f"app.py 不应直接调用 {forbidden_call}")
        # v10：展示口径只在服务层一份——app 不再复制时间常量 / 换算 / 状态名 /
        # kind 名，也不按规则 id 写分支（文案与键文本来自 snapshot.rule_presentation，
        # 选项来自 snapshot.rule_options）。
        duplicates = (
            "def slot_time(", "def slot_day(", "def day_time(", "def parse_day_time(",
            "def fmt_duration(", "def kind_label(", "SLOTS_PER_DAY =", "WEEK_SLOTS =",
            "DAY_START_SLOT =", "DAY_END_SLOT =", "STATUS_LABELS =", "KIND_LABEL =",
        )
        for marker in duplicates:
            self.assertNotIn(marker, source, f"app.py 不应再自带展示口径：{marker}")
        for marker in ('== "deadline"', '== "slack"', '"deadline" if', '"slack" if'):
            self.assertNotIn(marker, source, f"app.py 不应按规则名分支：{marker}")

    def test_non_gui_modules_never_import_tkinter(self):
        for name in NON_GUI_MODULES:
            path = SRC / f"{name}.py"
            self.assertTrue(path.is_file(), path)
            bad = [p for level, p in _imports(_parse(path)) if _is_tkinter(p)]
            self.assertEqual(bad, [], f"{name}.py 不得 import tkinter：{bad}")

    def test_core_does_not_depend_on_session(self):
        for name in CORE_MODULES:
            path = SRC / f"{name}.py"
            targets = [p for level, p in _imports(_parse(path))]
            for target in targets:
                parts = target.split(".")
                if parts and parts[0] == "src":
                    parts = parts[1:]
                self.assertNotIn(
                    "session", parts[:1],
                    f"core 模块 {name}.py 不得反向依赖 session.py",
                )

    def test_pure_core_has_no_demo_data_access(self):
        for name in PURE_CORE:
            path = SRC / f"{name}.py"
            tree = _parse(path)
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("demo_week.json", source, f"{name}.py 不应读写演示数据文件")
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotEqual(node.func.id, "open", f"{name}.py 不应直接 open() 文件")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(
                            alias.name.split(".")[0], ("json", "pickle", "sqlite3"),
                            f"{name}.py 不应做文件/数据读取：{alias.name}",
                        )
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(
                        (node.module or "").split(".")[0], ("json", "pickle", "sqlite3"),
                        f"{name}.py 不应做文件/数据读取：{node.module}",
                    )


if __name__ == "__main__":
    unittest.main()
