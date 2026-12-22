"""规则注册表 src.rules 的测试：单一映射、key_fn 形状、展示文案、未知规则。"""

from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import models  # noqa: E402
from src.rules import (  # noqa: E402
    DEFAULT_RULE,
    RULE_LABELS,
    RULES,
    RuleOption,
    RulePresentation,
    RuleSpec,
    all_rules,
    get_rule,
    registered_rule,
    rule_ids,
    rule_options,
)
from src.scheduler import Scheduler  # noqa: E402


class RuleRegistryTests(unittest.TestCase):
    def test_registry_default_and_ids(self):
        self.assertEqual(DEFAULT_RULE, "deadline")
        self.assertEqual(RULES, ("deadline", "slack"))
        self.assertEqual(rule_ids(), ("deadline", "slack"))
        self.assertEqual([spec.id for spec in all_rules()], ["deadline", "slack"])
        self.assertEqual([opt.id for opt in rule_options()], ["deadline", "slack"])
        self.assertEqual(len(all_rules()), 2)
        self.assertEqual(len(rule_options()), 2)
        self.assertIsInstance(rule_options(), tuple)
        for spec in all_rules():
            self.assertIsInstance(spec, RuleSpec)
            self.assertIs(get_rule(spec.id), spec)
            self.assertIsInstance(spec.option, RuleOption)
            self.assertEqual(spec.option.id, spec.id)

    def test_option_text_is_stable_and_complete(self):
        deadline_opt, slack_opt = rule_options()
        self.assertEqual(
            deadline_opt,
            RuleOption(
                id="deadline",
                label="截止时间优先",
                short="截止时间",
                hint="截止早的先做，同截止时重要度高先，再看难度",
            ),
        )
        self.assertEqual(
            slack_opt,
            RuleOption(
                id="slack",
                label="时间裕量优先",
                short="时间裕量",
                hint="裕量 = 截止前可用时间 − 剩余时长，越小越先做",
            ),
        )
        for opt in (deadline_opt, slack_opt):
            for value in (opt.id, opt.label, opt.short, opt.hint):
                self.assertIsInstance(value, str)
                self.assertTrue(value.strip())
        self.assertEqual(len({opt.id for opt in rule_options()}), 2)
        for spec in all_rules():
            self.assertEqual((spec.id, spec.label, spec.short, spec.hint), (
                spec.option.id, spec.option.label, spec.option.short, spec.option.hint
            ))

        # v10：展示元数据随 RuleSpec 走——助记、键说明、键文本、兜底解释都在
        # 注册表里，界面不再按规则名写 if/else。
        sample = models.HeapEntry(
            task_id="t", title="任务", key=(1,), slack=4, deadline=72, difficulty=2,
        )
        deadline_spec, slack_spec = get_rule("deadline"), get_rule("slack")
        for spec in (deadline_spec, slack_spec):
            self.assertIsNotNone(spec.presentation)
            self.assertIsInstance(spec.presentation, RulePresentation)
            self.assertTrue(spec.presentation.mnemonic.strip())
            self.assertTrue(spec.presentation.keyline.strip())
            self.assertTrue(callable(spec.note_fn))
        self.assertEqual(deadline_spec.presentation.mnemonic, "EDF: 先看截止")
        self.assertEqual(slack_spec.presentation.mnemonic, "SLACK: 先看裕量")
        self.assertEqual(deadline_spec.presentation.heap_text(sample), "截止 18:00")
        self.assertEqual(deadline_spec.presentation.candidate_text(sample),
                         "截止 18:00 · 裕 60 分")
        self.assertFalse(deadline_spec.presentation.heap_warn(sample))
        self.assertEqual(slack_spec.presentation.heap_text(sample), "裕 60 分")
        self.assertEqual(slack_spec.presentation.candidate_text(sample),
                         "裕 60 分 · 截止 18:00")
        self.assertFalse(slack_spec.presentation.heap_warn(sample))
        tight = models.HeapEntry(
            task_id="t", title="任务", key=(2,), slack=-2, deadline=80, difficulty=1,
        )
        self.assertTrue(slack_spec.presentation.heap_warn(tight))
        self.assertEqual(slack_spec.presentation.heap_text(tight), "裕 -30 分")
        self.assertIn("截止", deadline_spec.presentation.fallback_note("任务"))
        self.assertIn("裕量", slack_spec.presentation.fallback_note("任务"))
        # REV-01 回归：负截止槽也按 v9 界面的 slot_time（一天取模）显示，
        # 不能因为 HeapEntry.deadline_clock 对负数抛 ValueError 就把文案弄崩。
        for deadline, expected in ((-1, "23:45"), (-15, "20:15"), (-96, "00:00")):
            with self.subTest(deadline=deadline):
                negative = models.HeapEntry(
                    task_id="t", title="任务", key=(3,), slack=0,
                    deadline=deadline, difficulty=1,
                )
                self.assertEqual(deadline_spec.presentation.heap_text(negative),
                                 f"截止 {expected}")
                self.assertEqual(deadline_spec.presentation.candidate_text(negative),
                                 f"截止 {expected} · 裕 0 分")
                self.assertEqual(slack_spec.presentation.candidate_text(negative),
                                 f"裕 0 分 · 截止 {expected}")

    def test_models_aliases_are_derived_from_same_registry(self):
        # models 的兼容别名直接绑定 rules 的同一对象，不是另写一份映射。
        self.assertIs(models.RULES, RULES)
        self.assertIs(models.RULE_LABELS, RULE_LABELS)
        self.assertIs(models.DEFAULT_RULE, DEFAULT_RULE)
        self.assertEqual(models.RULE_LABELS, {opt.id: opt.label for opt in rule_options()})

    def test_key_fn_shapes_and_priority_order(self):
        for spec in all_rules():
            params = list(inspect.signature(spec.key_fn).parameters)
            self.assertEqual(params, ["task_id", "deadline", "difficulty", "slack", "importance"])
            self.assertTrue(callable(spec.key_fn))

        deadline = get_rule("deadline").key_fn
        slack = get_rule("slack").key_fn
        self.assertEqual(deadline("t", 72, 3, 4, 5), (72, -5, -3, "t"))
        self.assertEqual(deadline(task_id="t", deadline=72, difficulty=3, slack=4, importance=5),
                         (72, -5, -3, "t"))
        self.assertEqual(slack("t", 72, 3, 4, 5), (4, 72, -5, -3, "t"))
        self.assertEqual(slack(task_id="t", deadline=72, difficulty=3, slack=4, importance=5),
                         (4, 72, -5, -3, "t"))

        # EDF 先看 deadline；同截止时 -difficulty（难题优先），最后 id。
        self.assertLess(deadline("a", 10, 3, 100), deadline("b", 10, 1, 0))
        self.assertLess(deadline("a", 9, 1, 999), deadline("z", 10, 3, -5))
        self.assertLess(deadline("a", 10, 1, 5), deadline("b", 10, 1, -50))
        # slack 先看 slack；同 slack 再看 deadline、-difficulty、id。
        self.assertLess(slack("a", 20, 1, 1), slack("b", 10, 3, 2))
        self.assertLess(slack("a", 10, 1, 5), slack("b", 20, 3, 5))
        self.assertLess(slack("a", 10, 3, 5), slack("b", 10, 1, 5))
        self.assertLess(slack("a", 10, 1, 5), slack("b", 10, 1, 5))
        # 重要度只在规则打平时起作用：同截止 / 同裕量同截止，重要度高的先；
        # 它不越过截止或裕量这个主键。
        self.assertLess(deadline("a", 10, 1, 999, 5), deadline("b", 10, 3, 0, 2))
        self.assertLess(slack("a", 10, 1, 5, 5), slack("b", 10, 3, 5, 2))
        self.assertLess(deadline("a", 9, 1, 999, 1), deadline("b", 10, 3, 0, 5))
        self.assertLess(slack("a", 20, 1, 1, 1), slack("b", 10, 3, 2, 5))

    def test_unknown_rule_raises_clear_value_error(self):
        for bad in ("EDF", "", None, ["deadline"], {}, "slack "):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(ValueError) as ctx:
                    get_rule(bad)  # type: ignore[arg-type]
                message = str(ctx.exception)
                self.assertIn("未知规则", message)
                self.assertIn("deadline", message)
                self.assertIn("slack", message)

    def test_scheduler_uses_same_registry_and_rejects_unknown(self):
        for bad in ("bogus", "EDF", ""):
            with self.subTest(rule=bad):
                with self.assertRaises(ValueError) as ctx:
                    Scheduler([], [], now=0, rule=bad)
                self.assertIn("未知规则", str(ctx.exception))
        scheduler = Scheduler([], [], now=0)
        self.assertEqual(scheduler.rule, DEFAULT_RULE)
        with self.assertRaises(ValueError):
            scheduler.set_rule("bogus")
        self.assertEqual(scheduler.rule, DEFAULT_RULE)

        # v10：第三条规则通过 registered_rule 注入后，Scheduler 的键、决策
        # 说明、metrics.rule_label 与 PlanSession 快照全部跟着它走；退出 with
        # 后注册表恢复为内置两条，不存在"按键排对了但解释还是旧规则"的情况。
        from src import session as session_mod  # noqa: PLC0415

        note_calls = []

        def custom_note(chosen, candidates, skipped, status_by_id):
            note_calls.append((chosen.task_id, len(candidates), len(skipped)))
            return f"自定义规则：先排 {chosen.title}"

        presentation = RulePresentation(
            mnemonic="HARD: 先看难度",
            keyline="键 = (−难度, 截止槽, id)",
            heap_text=lambda entry: f"难度 {entry.difficulty}",
            candidate_text=lambda entry: f"难度 {entry.difficulty} · 截止 {entry.deadline}",
            fallback_note=lambda title: f"先排 {title}",
            heap_warn=lambda entry: False,
        )
        spec = RuleSpec(
            id="hard_first",
            label="难度优先",
            short="难度",
            hint="难度高者先做",
            key_fn=lambda task_id, deadline, difficulty, slack, importance: (-difficulty, deadline, task_id),
            note_fn=custom_note,
            presentation=presentation,
        )
        self.assertEqual(rule_ids(), ("deadline", "slack"))
        with registered_rule(spec):
            self.assertIs(get_rule("hard_first"), spec)
            self.assertEqual(rule_ids(), ("deadline", "slack", "hard_first"))
            self.assertEqual([opt.id for opt in rule_options()],
                             ["deadline", "slack", "hard_first"])
            session = session_mod.PlanSession()
            snapshot = session.set_rule("hard_first")
            self.assertEqual(snapshot.rule, "hard_first")
            self.assertEqual(snapshot.rule_label, "难度优先")
            self.assertIs(snapshot.rule_presentation, presentation)
            self.assertEqual(len(snapshot.rule_options), 3)
            self.assertEqual(snapshot.rule_options[-1].id, "hard_first")
            self.assertTrue(snapshot.decisions)
            self.assertTrue(all(decision.rule == "hard_first" for decision in snapshot.decisions))
            self.assertTrue(all(decision.note.startswith("自定义规则：")
                                for decision in snapshot.decisions))
            self.assertTrue(note_calls)
            # 新键真的参与排序：每一步选中的都是候选里难度最高的。
            for decision in snapshot.decisions:
                top = max(entry.difficulty for entry in decision.candidates)
                chosen = next(entry for entry in decision.candidates
                              if entry.task_id == decision.chosen_task_id)
                self.assertEqual(chosen.difficulty, top)
            # 已有规则 id 不许被覆盖。
            with self.assertRaises(ValueError):
                with registered_rule(get_rule("deadline")):
                    pass
            self.assertIs(get_rule("deadline"), all_rules()[0])
        # 退出后注册表完全恢复：第三条规则消失，内置两条还在原位。
        self.assertEqual(rule_ids(), ("deadline", "slack"))
        self.assertEqual(len(rule_options()), 2)
        with self.assertRaises(ValueError):
            get_rule("hard_first")


if __name__ == "__main__":
    unittest.main()
