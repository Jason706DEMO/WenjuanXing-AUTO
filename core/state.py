"""配置加载、Windows msvcrt 文件锁、JSON 进度存储、防乱码日志与简答题答案池。"""

from __future__ import annotations

import copy
import json
import msvcrt
import os
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

DEFAULT_FEEDBACK_POOL: list[str] = [
    "希望提高出餐速度，减少等待时间。",
    "建议增加新品，丰富菜品种类。",
    "希望价格更加实惠，多推出优惠套餐。",
    "加强店内卫生管理，及时清理餐桌。",
    "服务员的态度可以更加热情一些。",
    "希望菜品分量适当增加。",
    "改善店内就餐环境，提高舒适度。",
    "希望外卖包装更加严实。",
    "希望菜品口味保持稳定。",
    "建议增加学生专属优惠活动。",
    "希望提供更多健康、低油低盐的食品。",
    "完善会员积分和优惠制度。",
    "高峰期可以适当增加服务人员。",
    "及时处理顾客的意见和投诉。",
    "希望点餐流程更加便捷。",
    "加强食材新鲜度和食品安全管理。",
    "改善店内空调和通风条件。",
    "希望各个门店的服务质量保持一致。",
    "整体体验不错，希望继续保持。",
    "暂时没有需要改进的地方，目前比较满意。",
]

DEFAULT_CONFIG: dict[str, Any] = {
    "SURVEY_URL": "URL",
    "quota_mode": "balanced",
    "quota": {
        "target_yes": 230,
        "target_no": 50,
        "already_submitted": {"yes": 8, "no": 3},
        "test_plan": {"yes": 1, "no": 1},
        "answer_text": {"yes": "请继续作答", "no": "感谢您的参与"},
        "answer_value": {"yes": "1", "no": "2"},
        "fixed_order": ["yes", "no"],
    },
    "browser": {
        "channel": "auto",
        "viewport_width": 1280,
        "viewport_height": 900,
        "user_agent": "",
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
        "launch_args": ["--disable-blink-features=AutomationControlled"],
    },
    "timing": {
        "gap_production": [8.0, 15.0],
        "gap_slow": [20.0, 35.0],
        "gap_test": [0.8, 1.5],
        "initial_read_seconds": [2.5, 6.0],
        "final_review_seconds": [3.0, 7.0],
        "human_timing_ms": {
            "read_min": 650,
            "read_max": 1800,
            "click_min": 220,
            "click_max": 650,
            "text_key_min": 45,
            "text_key_max": 125,
            "pause_chance": 0.08,
            "pause_min": 1800,
            "pause_max": 4500,
        },
    },
    "retry_and_captcha": {
        "max_retry_per_survey": 3,
        "max_attempt_factor": 6,
        "captcha_detect": True,
        "captcha_manual_wait": 180,
        "captcha_auto_kick": True,
        "captcha_give_up": 3,
        "backoff_min_gap": 20.0,
        "cooldown_seconds": 600,
        "security_retry_limit": 2,
        "security_retry_delay": [12.0, 20.0],
    },
    "proxy": {
        "static_proxy": "",
        "rotating": {
            "enabled": False,
            "provider": "clash",
            "clash_proxy_port": 7897,
            "clash_api_url": "http://127.0.0.1:9097",
            "clash_secret": "",
            "proxy_group_name": "节点选择",
            "exclude_keywords": [
                "自动选择",
                "故障转移",
                "DIRECT",
                "REJECT",
                "剩余流量",
                "套餐到期",
                "官网",
                "网址",
            ],
            "api_extract_url": "",
            "proxy_scheme": "http",
            "switch_delay_seconds": 1.0,
            "request_timeout": 5.0,
        },
    },
    "feedback": {
        "pool_file": "assets/简答题答案池.txt",
        "no_repeat": True,
    },
    "paths": {
        "filler_js": "assets/filler.js",
        "state_file": "运行进度.json",
        "state_custom_file": "运行进度_自定义.json",
        "state_test_file": "运行进度_测试.json",
        "log_file": "运行日志.txt",
        "lock_file": "运行中.lock",
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def get_project_root() -> Path:
    """返回项目根目录：打包为 exe 后指向可执行文件所在目录，源码运行指向仓库根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resolve_path(project_root: Path, raw_path: str) -> Path:
    """将配置中的路径解析为绝对路径（相对路径基于项目根目录）。"""
    path = Path(raw_path)
    return path if path.is_absolute() else (project_root / path)


def load_config(config_path: str | Path) -> dict[str, Any]:
    """读取 JSON 配置文件并与默认配置深度合并。"""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"未找到配置文件：{path}（首次使用请将 config.example.json 复制并重命名为 config.json）"
        )

    with path.open("r", encoding="utf-8-sig") as f:
        user_cfg = json.load(f)
    if not isinstance(user_cfg, dict):
        raise ValueError(f"配置文件根节点必须为 JSON 对象：{path}")

    merged = _deep_merge(DEFAULT_CONFIG, user_cfg)
    if "survey_url" in user_cfg and "SURVEY_URL" not in user_cfg:
        merged["SURVEY_URL"] = str(user_cfg["survey_url"] or "")
    merged["SURVEY_URL"] = str(merged.get("SURVEY_URL") or "").strip()
    return merged


def get_resource_path(project_root: Path, raw_path: str) -> Path:
    """解析资源文件路径：优先读取项目根目录（允许外部编辑），打包环境下找不到时回退到 _MEIPASS。"""
    candidate = resolve_path(project_root, raw_path)
    if candidate.exists() or not getattr(sys, "frozen", False):
        return candidate
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / raw_path
        if bundled.exists():
            return bundled
    return candidate


def save_config(config_path: str | Path, config: dict[str, Any]) -> None:
    """将配置字典以格式化 UTF-8 JSON 写入配置文件。"""
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
        f.write("\n")


class Logger:
    """支持 Windows 终端防乱码输出、UTF-8 日志文件追加与实时 UI 回调的日志器。"""

    def __init__(
        self,
        log_file: str | Path | None = None,
        on_log: Callable[[str], None] | None = None,
    ):
        self.log_file = Path(log_file) if log_file else None
        self.on_log = on_log

    def log(self, msg: str) -> None:
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
            safe_line = line.encode(encoding, errors="replace").decode(encoding, errors="replace")
            print(safe_line, flush=True)

        if self.log_file is not None:
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                with self.log_file.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass

        if self.on_log is not None:
            try:
                self.on_log(line)
            except Exception:
                pass


class InstanceLockError(RuntimeError):
    """已有脚本实例正在运行时抛出。"""


class WindowsInstanceLock:
    """基于 Windows msvcrt 的单实例文件锁上下文管理器。"""

    def __init__(self, lock_file: str | Path):
        self.lock_file = Path(lock_file)
        self._handle = None

    def acquire(self) -> bool:
        handle = None
        try:
            self.lock_file.parent.mkdir(parents=True, exist_ok=True)
            handle = self.lock_file.open("a+b")
            if self.lock_file.stat().st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            self._handle = handle
            return True
        except (OSError, IOError):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass
            return False

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        try:
            handle.close()
        except Exception:
            pass

    def __enter__(self) -> "WindowsInstanceLock":
        if not self.acquire():
            raise InstanceLockError("已有一个问卷脚本正在运行，本次拒绝启动。请勿重复启动。")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


class ProgressStore:
    """JSON 断点续传进度读写（临时文件 + fsync + 原子替换）。"""

    def __init__(self, state_path: str | Path, logger: Logger):
        self.state_path = Path(state_path)
        self.logger = logger

    def reset(self) -> bool:
        if self.state_path.is_file():
            self.state_path.unlink()
            self.logger.log(f"已清空进度文件 {self.state_path.name}")
            return True
        return False

    def load(
        self,
        url: str,
        expected_quota: dict[str, int] | None = None,
        allow_restart_if_done: bool = False,
    ) -> dict[str, Any] | None:
        try:
            if self.state_path.is_file():
                with self.state_path.open("r", encoding="utf-8") as f:
                    st = json.load(f)
                if st.get("url") != url or not isinstance(st.get("done"), dict):
                    self.logger.log("进度文件与当前问卷不一致，按新任务重新计数")
                    return None
                if expected_quota is not None:
                    if st.get("quota") != expected_quota:
                        self.logger.log("进度文件配额与当前任务不一致，按新任务重新计数")
                        return None
                    if allow_restart_if_done and all(
                        int(st["done"].get(k, 0)) >= expected_quota[k] for k in expected_quota
                    ):
                        self.logger.log("上次同配额任务已完成，本次按新任务重新计数")
                        return None
                return st
        except Exception as e:
            self.logger.log(f"读取进度文件失败，重新计数: {e}")
        return None

    def save(self, state: dict[str, Any]) -> None:
        state["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        temp_path = self.state_path.with_name(self.state_path.name + ".tmp")
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            with temp_path.open("w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, self.state_path)
        except Exception as e:
            self.logger.log(f"写进度文件失败: {e}")


class FeedbackPool:
    """简答题答案池管理器，支持无重复洗牌抽签（先预览、提交成功后再消费）。"""

    def __init__(self, pool_file: str | Path, logger: Logger, no_repeat: bool = True):
        self.pool_file = Path(pool_file)
        self.logger = logger
        self.no_repeat = no_repeat
        self._pool_cache: list[str] | None = None
        self._bag: list[str] = []

    def get_pool(self) -> list[str]:
        if self._pool_cache is not None:
            return self._pool_cache

        pool: list[str] = []
        try:
            if self.pool_file.is_file():
                with self.pool_file.open("r", encoding="utf-8-sig") as f:
                    for line in f:
                        text = line.strip()
                        if text and not text.startswith("#"):
                            pool.append(text)
                if pool:
                    self.logger.log(f"已从 {self.pool_file.name} 读取 {len(pool)} 条简答题答案")
        except Exception as e:
            self.logger.log(f"读取答案文件失败，改用内置答案池: {e}")

        if not pool:
            pool = [t.strip() for t in DEFAULT_FEEDBACK_POOL if t and t.strip()]
            if pool:
                self.logger.log(f"已使用内置答案池，共 {len(pool)} 条简答题答案")

        self._pool_cache = pool
        return self._pool_cache

    def _ensure_bag(self, min_size: int) -> None:
        pool = self.get_pool()
        if not pool:
            return
        while len(self._bag) < min_size:
            batch = list(pool)
            random.shuffle(batch)
            self._bag = batch + self._bag

    def peek(self, count: int) -> list[str]:
        """预取 count 条答案，不立即从洗牌袋中扣除。"""
        pool = self.get_pool()
        need = max(1, int(count))
        if not pool:
            return ["FEEDBACK_TEXT_PLACEHOLDER"]
        if not self.no_repeat or len(pool) == 1:
            return [random.choice(pool) for _ in range(need)]
        self._ensure_bag(need)
        return [self._bag[-1 - i] for i in range(need)]

    def consume(self, used: int) -> None:
        """在提交确认成功后，扣除实际使用的答案条数。"""
        pool = self.get_pool()
        if not pool or not self.no_repeat or len(pool) == 1 or used <= 0:
            return
        del self._bag[-min(int(used), len(self._bag)) :]

    def pick(self) -> str:
        """直接抽取并消费一条答案。"""
        text = self.peek(1)[0]
        self.consume(1)
        return text
