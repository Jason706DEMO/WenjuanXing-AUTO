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
    get_resource_path,
    load_config,
    resolve_path,
    save_config,
)
from .web_ui import UiController, launch_web_ui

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
    "UiController",
    "WindowsInstanceLock",
    "build_quota_plan",
    "get_project_root",
    "get_resource_path",
    "launch_web_ui",
    "load_config",
    "resolve_path",
    "save_config",
]
