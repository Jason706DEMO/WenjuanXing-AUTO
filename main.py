"""问卷星自动化 V4（Windows 模块化统一版）Web UI / CLI / 控制台菜单统一入口。"""

from __future__ import annotations

import argparse
import asyncio
import sys
import traceback
from pathlib import Path

from core import (
    BrowserManager,
    FeedbackPool,
    InstanceLockError,
    Logger,
    ProgressStore,
    ProxyManager,
    SurveyRunner,
    WindowsInstanceLock,
    build_quota_plan,
    get_project_root,
    launch_web_ui,
    load_config,
    resolve_path,
)

PROJECT_ROOT = get_project_root()
APP_VERSION = "V4（Windows 模块化统一版）"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=f"问卷星自动化 {APP_VERSION}：Web 控制台 + 动态平衡/固定配额 + 断点续传 + 代理轮换"
    )
    parser.add_argument(
        "--config",
        default=str(PROJECT_ROOT / "config.json"),
        help="配置文件路径，默认使用程序同级目录下的 config.json",
    )
    parser.add_argument("--ui", action="store_true", help="启动图形化 Web UI 控制面板（双击默认模式）")
    parser.add_argument("--menu", action="store_true", help="启动命令行数字菜单交互模式")
    parser.add_argument(
        "--browser-ui",
        action="store_true",
        help="配合 --ui 或无参数启动时，直接使用系统浏览器打开控制面板而不启用桌面独立窗口",
    )
    parser.add_argument("--port", type=int, default=0, help="指定 Web UI 本地监听端口，默认随机可用端口")
    parser.add_argument("--plan", action="store_true", help="仅打印配额与运行配置，不启动浏览器")
    parser.add_argument("--test", action="store_true", help="测试跑：是 1 份 / 否 1 份，使用独立进度文件")
    parser.add_argument("--yes", type=int, default=None, help="自定义本次只跑「是」多少份")
    parser.add_argument("--no", type=int, default=None, help="自定义本次只跑「否」多少份")
    parser.add_argument("--slow", action="store_true", help="慢速模式：拉长份间间隔，降低安全校验触发率")
    parser.add_argument(
        "--browser",
        choices=("auto", "msedge", "chrome", "chromium"),
        default=None,
        help="指定 Windows 浏览器通道，默认按 msedge -> chrome -> chromium 自动回退",
    )
    parser.add_argument("--height", type=int, default=None, help="自定义浏览器视口高度（默认 900）")
    parser.add_argument("--proxy", default=None, help="指定静态代理地址，如 http://127.0.0.1:7897")
    parser.add_argument(
        "--rotating-proxy",
        action="store_true",
        help="启用动态代理轮换（按 config.json 中 proxy.rotating 配置切换 Clash 节点或提取 IP 池）",
    )
    parser.add_argument(
        "--quota-mode",
        choices=("balanced", "fixed"),
        default=None,
        help="配额调度模式：balanced（动态比例平衡）或 fixed（固定配额顺序）",
    )
    parser.add_argument("--batch", type=int, default=0, help="每跑 N 份整体休息一次，0 = 不休息")
    parser.add_argument("--rest", type=int, default=600, help="每批之间的休息秒数，默认 600")
    parser.add_argument("--reset", action="store_true", help="清空当前模式的进度文件后重新开始")
    parser.add_argument("--wait-captcha", type=int, default=None, help="人工处理验证码的最大等待秒数，0 = 不等")
    parser.add_argument("--no-captcha", action="store_true", help="关闭验证码检测")
    return parser


def prompt_interactive_argv() -> list[str] | None:
    """命令行菜单交互（--menu）：返回映射后的 CLI 参数列表；返回 None 表示退出。"""
    print("=" * 60)
    print(f"  WenjuanXing-AUTO {APP_VERSION}")
    print(f"  工作目录：{PROJECT_ROOT}")
    print("=" * 60)
    print("请选择运行模式（输入数字后按回车）：")
    print("  1. 预览配额计划（等同 --plan）")
    print("  2. 测试模式（等同 --test：是 1 份 / 否 1 份）")
    print("  3. 正式开跑（默认速度）")
    print("  4. 慢速开跑（等同 --slow，推荐单 IP 防风控）")
    print("  5. 清空当前进度（等同 --reset）")
    print("  6. 打开 Web 图形控制台（等同 --ui）")
    print("  0. 退出")
    print("=" * 60)

    menu_map: dict[str, list[str] | None] = {
        "1": ["--plan"],
        "2": ["--test"],
        "3": [],
        "4": ["--slow"],
        "5": ["--reset"],
        "6": ["--ui"],
        "0": None,
        "q": None,
    }

    while True:
        try:
            choice = input("请输入选项 [1-6，0 退出]：").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消启动。")
            return None
        if choice in menu_map:
            return menu_map[choice]
        print("输入无效，请输入 1~6 之间的数字（或输入 0 退出）。")


def pause_before_exit() -> None:
    """在交互模式退出前停顿等待回车，防止窗口闪退看不到报错。"""
    try:
        input("\n按回车键关闭窗口...")
    except (EOFError, KeyboardInterrupt):
        pass


def build_runner(args: argparse.Namespace) -> tuple[SurveyRunner, Path, Logger]:
    config = load_config(args.config)
    paths_cfg = config.get("paths", {})
    log_file = resolve_path(PROJECT_ROOT, paths_cfg.get("log_file", "运行日志.txt"))
    lock_file = resolve_path(PROJECT_ROOT, paths_cfg.get("lock_file", "运行中.lock"))

    logger = Logger(None if args.plan else log_file)
    quota_plan = build_quota_plan(config, args, PROJECT_ROOT)
    progress_store = ProgressStore(quota_plan.state_path, logger)

    feedback_cfg = config.get("feedback", {})
    pool_file = resolve_path(PROJECT_ROOT, feedback_cfg.get("pool_file", "assets/简答题答案池.txt"))
    feedback_pool = FeedbackPool(
        pool_file=pool_file,
        logger=logger,
        no_repeat=bool(feedback_cfg.get("no_repeat", True)),
    )

    proxy_manager = ProxyManager(
        proxy_config=config.get("proxy", {}),
        logger=logger,
        cli_proxy=args.proxy,
        cli_rotating=args.rotating_proxy,
    )
    browser_manager = BrowserManager(
        browser_config=config.get("browser", {}),
        proxy_manager=proxy_manager,
        logger=logger,
        cli_browser=args.browser,
        cli_height=args.height,
    )

    runner = SurveyRunner(
        config=config,
        quota_plan=quota_plan,
        browser_manager=browser_manager,
        progress_store=progress_store,
        feedback_pool=feedback_pool,
        logger=logger,
        project_root=PROJECT_ROOT,
        batch_size=args.batch,
        rest_seconds=args.rest,
        reset_progress=args.reset,
        wait_captcha_override=args.wait_captcha,
        no_captcha=args.no_captcha,
        app_version=APP_VERSION,
    )
    return runner, lock_file, logger


def _run_cli(args: argparse.Namespace) -> int:
    try:
        runner, lock_file, logger = build_runner(args)
    except Exception as e:
        print(f"❌ 初始化配置失败：{e}", file=sys.stderr)
        return 1

    if args.plan:
        return asyncio.run(runner.run(plan_only=True))

    try:
        with WindowsInstanceLock(lock_file):
            return asyncio.run(runner.run(plan_only=False))
    except InstanceLockError as e:
        logger.log(f"❌ {e}")
        return 2
    except KeyboardInterrupt:
        logger.log("已手动中断（Ctrl+C），进度已保存，下次运行自动续跑。")
        return 130


def main(argv: list[str] | None = None) -> int:
    is_double_click = argv is None and len(sys.argv) == 1
    need_pause = False

    try:
        parser = build_parser()
        raw_argv = list(argv) if argv is not None else sys.argv[1:]
        args = parser.parse_args(raw_argv)

        if args.menu:
            need_pause = True
            chosen_argv = prompt_interactive_argv()
            if chosen_argv is None:
                return 0
            args = parser.parse_args(chosen_argv)

        # 双击无参数启动或显式传入 --ui 时打开 Web UI 控制台
        if is_double_click or args.ui:
            return launch_web_ui(
                project_root=PROJECT_ROOT,
                config_path=Path(args.config),
                app_version=APP_VERSION,
                port=args.port,
                browser_only=args.browser_ui,
            )

        return _run_cli(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    except Exception as exc:
        need_pause = need_pause or is_double_click
        print(f"\n❌ 程序运行出现未捕获异常：{exc}", file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        if need_pause:
            pause_before_exit()


if __name__ == "__main__":
    sys.exit(main())
