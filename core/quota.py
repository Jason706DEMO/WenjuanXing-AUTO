"""配额策略模块：支持动态比例平衡（balanced）与固定配额顺序（fixed）两种算法。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .state import resolve_path

VALID_QUOTA_MODES = ("balanced", "fixed")


@dataclass(frozen=True)
class QuotaPlan:
    """一次运行任务的配额与调度计划。"""

    quota: dict[str, int]
    total: dict[str, int]
    already_submitted: dict[str, int]
    quota_mode: str
    run_mode: str
    state_path: Path
    gap: tuple[float, float]
    is_ephemeral: bool
    fixed_order: tuple[str, ...] = ("yes", "no")


class QuotaStrategy:
    """整合 V2.5 动态比例平衡（balanced）与 V2.7 固定配额（fixed）调度策略。"""

    def __init__(
        self,
        plan: dict[str, int],
        mode: str = "balanced",
        fixed_order: tuple[str, ...] = ("yes", "no"),
    ):
        if mode not in VALID_QUOTA_MODES:
            raise ValueError(f"不支持的配额模式：{mode!r}，可选：{', '.join(VALID_QUOTA_MODES)}")
        self.plan = {k: max(0, int(v)) for k, v in plan.items()}
        self.mode = mode
        self.fixed_order = tuple(fixed_order) if fixed_order else ("yes", "no")

    def pick_next(self, remaining: dict[str, int]) -> str | None:
        """根据剩余配额与策略模式选择下一份第 1 题的目标选项。"""
        live = {k: int(v) for k, v in remaining.items() if int(v) > 0}
        if not live:
            return None

        if self.mode == "fixed":
            for key in self.fixed_order:
                if live.get(key, 0) > 0:
                    return key
            return next(iter(live))

        # balanced（V2.5 动态比例平衡）：谁的剩余占比高于目标占比最多就先补谁
        left = sum(live.values())
        total = sum(self.plan.values()) or 1
        return max(live, key=lambda k: live[k] / left - self.plan.get(k, 0) / total)

    def preview_sequence(self, remaining: dict[str, int], limit: int = 12) -> list[str]:
        """在不修改原配额的前提下预览前 limit 份的投放顺序。"""
        sim = {k: max(0, int(v)) for k, v in remaining.items()}
        seq: list[str] = []
        for _ in range(max(0, limit)):
            nxt = self.pick_next(sim)
            if nxt is None:
                break
            seq.append(nxt)
            sim[nxt] -= 1
        return seq

    def describe(self) -> str:
        if self.mode == "fixed":
            order_text = " -> ".join(self.fixed_order)
            return f"fixed（固定配额模式：按 {order_text} 顺序定额投放，提交确认成功才扣减）"
        return "balanced（动态比例平衡：按目标占比均匀穿插投放，总数精确收敛）"


def _to_pair(values: Any, default: tuple[float, float]) -> tuple[float, float]:
    if isinstance(values, (list, tuple)) and len(values) == 2:
        lo, hi = float(values[0]), float(values[1])
        return (lo, max(lo, hi))
    return default


def build_quota_plan(config: dict[str, Any], args: Any, project_root: Path) -> QuotaPlan:
    """结合 config.json 与命令行参数生成最终的 QuotaPlan。"""
    quota_cfg = config.get("quota", {})
    timing_cfg = config.get("timing", {})
    paths_cfg = config.get("paths", {})

    quota_mode = (getattr(args, "quota_mode", None) or config.get("quota_mode") or "balanced").strip().lower()
    if quota_mode not in VALID_QUOTA_MODES:
        raise ValueError(f"配置中的 quota_mode 无效：{quota_mode!r}，可选：balanced / fixed")

    gap_production = _to_pair(timing_cfg.get("gap_production"), (8.0, 15.0))
    gap_slow = _to_pair(timing_cfg.get("gap_slow"), (20.0, 35.0))
    gap_test = _to_pair(timing_cfg.get("gap_test"), (0.8, 1.5))

    state_file = resolve_path(project_root, paths_cfg.get("state_file", "运行进度.json"))
    state_custom_file = resolve_path(project_root, paths_cfg.get("state_custom_file", "运行进度_自定义.json"))
    state_test_file = resolve_path(project_root, paths_cfg.get("state_test_file", "运行进度_测试.json"))

    raw_order = quota_cfg.get("fixed_order") or ["yes", "no"]
    fixed_order = tuple(str(x) for x in raw_order if x in ("yes", "no")) or ("yes", "no")

    already_raw = quota_cfg.get("already_submitted") or {}
    already_submitted = {
        "yes": max(0, int(already_raw.get("yes", 0))),
        "no": max(0, int(already_raw.get("no", 0))),
    }

    if getattr(args, "test", False):
        test_raw = quota_cfg.get("test_plan") or {"yes": 1, "no": 1}
        plan = {
            "yes": max(0, int(test_raw.get("yes", 1))),
            "no": max(0, int(test_raw.get("no", 1))),
        }
        total = dict(plan)
        state_path = state_test_file
        gap = gap_test
        run_mode = "测试"
        is_ephemeral = True
    elif getattr(args, "yes", None) is not None or getattr(args, "no", None) is not None:
        plan = {
            "yes": max(0, int(getattr(args, "yes", None) or 0)),
            "no": max(0, int(getattr(args, "no", None) or 0)),
        }
        total = dict(plan)
        state_path = state_custom_file
        gap = gap_production
        run_mode = "自定义"
        is_ephemeral = True
    else:
        total = {
            "yes": max(0, int(quota_cfg.get("target_yes", 230))),
            "no": max(0, int(quota_cfg.get("target_no", 50))),
        }
        plan = {k: max(0, total[k] - already_submitted[k]) for k in total}
        state_path = state_file
        gap = gap_production
        run_mode = "正式"
        is_ephemeral = False

    if getattr(args, "slow", False):
        gap = gap_slow

    return QuotaPlan(
        quota=plan,
        total=total,
        already_submitted=already_submitted,
        quota_mode=quota_mode,
        run_mode=run_mode,
        state_path=state_path,
        gap=gap,
        is_ephemeral=is_ephemeral,
        fixed_order=fixed_order,
    )
