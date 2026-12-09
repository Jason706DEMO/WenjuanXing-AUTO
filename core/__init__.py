"""问卷星自动化核心模块（Windows 专用统一架构）。"""

from .browser import BrowserManager, ProxyManager
from .quota import QuotaPlan, QuotaStrategy, build_quota_plan
from .runner import SurveyRunner
from .state import (
    DEFAULT_CONFIG,
    FeedbackPool,
    InstanceLockError,
    Logger,
    ProgressStore,
    WindowsInstanceLock,
    get_project_root,
    load_config,
    resolve_path,
)

__all__ = [
    "BrowserManager",
    "DEFAULT_CONFIG",
    "FeedbackPool",
    "InstanceLockError",
    "Logger",
    "ProgressStore",
    "ProxyManager",
    "QuotaPlan",
    "QuotaStrategy",
    "SurveyRunner",
    "WindowsInstanceLock",
    "build_quota_plan",
    "get_project_root",
    "load_config",
    "resolve_path",
]
