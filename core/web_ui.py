"""本地 Web UI 控制器与桌面窗口启动器（标准库 ThreadingHTTPServer + pywebview / 浏览器回退）。"""

from __future__ import annotations

import asyncio
import copy
import json
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

from .browser import BrowserManager, ProxyManager
from .quota import QuotaStrategy, build_quota_plan
from .runner import SurveyRunner
from .state import (
    DEFAULT_CONFIG,
    FeedbackPool,
    InstanceLockError,
    Logger,
    ProgressStore,
    WindowsInstanceLock,
    get_resource_path,
    load_config,
    resolve_path,
    save_config,
)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _build_run_args(options: dict[str, Any]) -> SimpleNamespace:
    run_mode = str(options.get("run_mode") or "production").strip().lower()
    is_test = run_mode == "test"
    custom_yes = options.get("custom_yes")
    custom_no = options.get("custom_no")
    if run_mode != "custom":
        custom_yes = None
        custom_no = None

    proxy_mode = str(options.get("proxy_mode") or "").strip().lower()
    cli_proxy: str | None = None
    cli_rotating = False
    if proxy_mode == "none":
        cli_proxy = ""
    elif proxy_mode == "static":
        cli_proxy = str(options.get("static_proxy") or "").strip()
    elif proxy_mode == "rotating":
        cli_rotating = True

    wait_raw = options.get("wait_captcha")
    wait_captcha = None if wait_raw in (None, "") else max(0, int(wait_raw))

    height_raw = options.get("height")
    height = None if height_raw in (None, "") else max(600, int(height_raw))

    return SimpleNamespace(
        test=is_test,
        yes=None if custom_yes in (None, "") else max(0, int(custom_yes)),
        no=None if custom_no in (None, "") else max(0, int(custom_no)),
        slow=bool(options.get("slow", False)),
        quota_mode=options.get("quota_mode") or None,
        browser=options.get("browser") or None,
        height=height,
        proxy=cli_proxy,
        rotating_proxy=cli_rotating,
        batch=max(0, int(options.get("batch") or 0)),
        rest=max(0, int(options.get("rest") or 600)),
        reset=bool(options.get("reset", False)),
        wait_captcha=wait_captcha,
        no_captcha=bool(options.get("no_captcha", False)),
    )


class UiController:
    """管理 Web UI 状态、配置读写、日志缓冲与后台任务生命周期。"""

    def __init__(
        self,
        project_root: Path,
        config_path: Path,
        app_version: str = "V4（Windows 模块化统一版）",
    ):
        self.project_root = project_root
        self.config_path = config_path
        self.app_version = app_version

        self._lock = threading.RLock()
        self._logs: list[dict[str, Any]] = []
        self._log_seq = 0
        self._max_logs = 600

        self._status = "idle"
        self._progress: dict[str, Any] = {}
        self._last_error = ""
        self._stop_event: threading.Event | None = None
        self._worker_thread: threading.Thread | None = None
        self._server: ThreadingHTTPServer | None = None
        self._shutdown_event = threading.Event()

        self.ensure_config_exists()
        self.append_log(f"控制台已就绪（{self.app_version}），工作目录：{self.project_root}")

    def attach_server(self, server: ThreadingHTTPServer) -> None:
        self._server = server

    def ensure_config_exists(self) -> None:
        if self.config_path.is_file():
            return
        example_path = self.project_root / "config.example.json"
        if example_path.is_file():
            data = load_config(example_path)
            save_config(self.config_path, data)
        else:
            save_config(self.config_path, copy.deepcopy(DEFAULT_CONFIG))

    def append_log(self, line: str) -> None:
        with self._lock:
            self._log_seq += 1
            self._logs.append({"seq": self._log_seq, "text": line})
            if len(self._logs) > self._max_logs:
                self._logs = self._logs[-self._max_logs :]

    def _on_runner_progress(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self._progress = dict(payload)

    def get_ui_html_path(self) -> Path:
        return get_resource_path(self.project_root, "assets/ui.html")

    def get_config(self) -> dict[str, Any]:
        self.ensure_config_exists()
        return load_config(self.config_path)

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._status in ("running", "stopping"):
                raise RuntimeError("任务运行中暂不可修改并保存配置，请先安全停止任务。")
            current = self.get_config()
            merged = _deep_merge(current, patch)
            merged["SURVEY_URL"] = str(merged.get("SURVEY_URL") or "").strip()
            save_config(self.config_path, merged)
            self.append_log("💾 已保存配置到 config.json")
            return merged

    def compute_plan(
        self,
        options: dict[str, Any] | None = None,
        config_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = _deep_merge(self.get_config(), config_override or {})
        args = _build_run_args(options or {})
        qp = build_quota_plan(cfg, args, self.project_root)
        strategy = QuotaStrategy(
            plan=qp.quota,
            mode=qp.quota_mode,
            fixed_order=qp.fixed_order,
        )

        silent_logger = Logger(None)
        store = ProgressStore(qp.state_path, silent_logger)
        saved = store.load(
            str(cfg.get("SURVEY_URL") or "").strip(),
            expected_quota=qp.quota if qp.is_ephemeral else None,
            allow_restart_if_done=False,
        )
        saved_done = (
            {k: min(int(saved.get("done", {}).get(k, 0)), qp.quota[k]) for k in qp.quota}
            if saved
            else {"yes": 0, "no": 0}
        )
        remaining = {k: max(0, qp.quota[k] - saved_done[k]) for k in qp.quota}
        preview = strategy.preview_sequence(remaining if sum(remaining.values()) > 0 else qp.quota, limit=12)

        proxy_pm = ProxyManager(
            proxy_config=cfg.get("proxy", {}),
            logger=silent_logger,
            cli_proxy=args.proxy,
            cli_rotating=args.rotating_proxy,
        )
        browser_bm = BrowserManager(
            browser_config=cfg.get("browser", {}),
            proxy_manager=proxy_pm,
            logger=silent_logger,
            cli_browser=args.browser,
            cli_height=args.height,
        )

        return {
            "run_mode": qp.run_mode,
            "quota_mode": qp.quota_mode,
            "strategy_desc": strategy.describe(),
            "quota": qp.quota,
            "total": qp.total,
            "already_submitted": qp.already_submitted,
            "saved_done": saved_done,
            "remaining": remaining,
            "saved_attempts": int((saved or {}).get("attempts", 0)),
            "preview_sequence": preview,
            "gap": list(qp.gap),
            "state_file": qp.state_path.name,
            "proxy_desc": proxy_pm.describe(),
            "browser_choice": browser_bm.browser_choice,
            "viewport": f"{browser_bm.viewport_width}x{browser_bm.viewport_height}",
        }

    def get_state(self, since_seq: int = 0, options: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self.get_config()
        plan = self.compute_plan(options=options)
        with self._lock:
            logs = [item for item in self._logs if item["seq"] > since_seq]
            return {
                "app_version": self.app_version,
                "project_root": str(self.project_root),
                "status": self._status,
                "last_error": self._last_error,
                "progress": dict(self._progress),
                "logs": logs,
                "latest_seq": self._log_seq,
                "config": cfg,
                "plan": plan,
            }

    def start_run(self, options: dict[str, Any], config_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if self._status in ("running", "stopping"):
                raise RuntimeError("当前已有任务在运行，请勿重复启动。")

            cfg = self.get_config()
            if config_patch:
                cfg = _deep_merge(cfg, config_patch)
                cfg["SURVEY_URL"] = str(cfg.get("SURVEY_URL") or "").strip()
                save_config(self.config_path, cfg)

            args = _build_run_args(options)
            paths_cfg = cfg.get("paths", {})
            log_file = resolve_path(self.project_root, paths_cfg.get("log_file", "运行日志.txt"))
            lock_file = resolve_path(self.project_root, paths_cfg.get("lock_file", "运行中.lock"))

            logger = Logger(log_file, on_log=self.append_log)
            quota_plan = build_quota_plan(cfg, args, self.project_root)
            progress_store = ProgressStore(quota_plan.state_path, logger)

            feedback_cfg = cfg.get("feedback", {})
            pool_file = resolve_path(
                self.project_root, feedback_cfg.get("pool_file", "assets/简答题答案池.txt")
            )
            feedback_pool = FeedbackPool(
                pool_file=pool_file,
                logger=logger,
                no_repeat=bool(feedback_cfg.get("no_repeat", True)),
            )

            proxy_manager = ProxyManager(
                proxy_config=cfg.get("proxy", {}),
                logger=logger,
                cli_proxy=args.proxy,
                cli_rotating=args.rotating_proxy,
            )
            browser_manager = BrowserManager(
                browser_config=cfg.get("browser", {}),
                proxy_manager=proxy_manager,
                logger=logger,
                cli_browser=args.browser,
                cli_height=args.height,
            )

            stop_event = threading.Event()
            runner = SurveyRunner(
                config=cfg,
                quota_plan=quota_plan,
                browser_manager=browser_manager,
                progress_store=progress_store,
                feedback_pool=feedback_pool,
                logger=logger,
                project_root=self.project_root,
                batch_size=args.batch,
                rest_seconds=args.rest,
                reset_progress=args.reset,
                wait_captcha_override=args.wait_captcha,
                no_captcha=args.no_captcha,
                app_version=self.app_version,
                stop_event=stop_event,
                on_progress=self._on_runner_progress,
            )

            if not runner.survey_url.startswith(("http://", "https://")):
                raise ValueError("请先填写有效的 SURVEY_URL（需以 http:// 或 https:// 开头）。")

            self._stop_event = stop_event
            self._last_error = ""
            self._status = "running"

            def worker() -> None:
                exit_code = 1
                try:
                    with WindowsInstanceLock(lock_file):
                        exit_code = asyncio.run(runner.run(plan_only=False))
                except InstanceLockError as exc:
                    with self._lock:
                        self._last_error = str(exc)
                    logger.log(f"❌ {exc}")
                except Exception as exc:
                    with self._lock:
                        self._last_error = str(exc)
                    logger.log(f"❌ 运行异常：{exc}")
                finally:
                    with self._lock:
                        if self._progress.get("status") == "running":
                            self._progress["status"] = "finished" if exit_code == 0 else "error"
                        self._status = "idle"
                        self._stop_event = None

            self._worker_thread = threading.Thread(target=worker, name="wjx-runner", daemon=True)
            self._worker_thread.start()
            return {"started": True, "status": self._status}

    def stop_run(self) -> dict[str, Any]:
        with self._lock:
            if self._status == "idle" or self._stop_event is None:
                return {"stopping": False, "status": self._status}
            self._stop_event.set()
            self._status = "stopping"
            self.append_log("⏹ 已发送安全停止信号，等待当前步骤收尾并保存进度…")
            return {"stopping": True, "status": self._status}

    def reset_progress(self, options: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if self._status in ("running", "stopping"):
                raise RuntimeError("任务运行中无法清空进度，请先停止任务。")
            cfg = self.get_config()
            args = _build_run_args(options or {})
            qp = build_quota_plan(cfg, args, self.project_root)
            logger = Logger(None, on_log=self.append_log)
            store = ProgressStore(qp.state_path, logger)
            removed = store.reset()
            if not removed:
                self.append_log(f"当前没有需要清空的进度文件：{qp.state_path.name}")
            self._progress = {}
            return {"reset": True, "removed": removed, "state_file": qp.state_path.name}

    def get_feedback_text(self) -> dict[str, Any]:
        cfg = self.get_config()
        rel = cfg.get("feedback", {}).get("pool_file", "assets/简答题答案池.txt")
        pool_path = resolve_path(self.project_root, rel)
        if not pool_path.is_file():
            bundled = get_resource_path(self.project_root, rel)
            content = bundled.read_text(encoding="utf-8-sig") if bundled.is_file() else ""
        else:
            content = pool_path.read_text(encoding="utf-8-sig")
        lines = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        return {"path": str(pool_path), "content": content, "count": len(lines)}

    def save_feedback_text(self, content: str) -> dict[str, Any]:
        with self._lock:
            if self._status in ("running", "stopping"):
                raise RuntimeError("任务运行中暂不可保存答案池，请先安全停止任务。")
            cfg = self.get_config()
            rel = cfg.get("feedback", {}).get("pool_file", "assets/简答题答案池.txt")
            pool_path = resolve_path(self.project_root, rel)
            pool_path.parent.mkdir(parents=True, exist_ok=True)
            pool_path.write_text(content, encoding="utf-8")
            lines = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            self.append_log(f"💾 已更新简答题答案池（{pool_path.name}，有效条数：{len(lines)}）")
            return {"saved": True, "count": len(lines)}

    def wait_for_stop(self, timeout: float = 5.0) -> None:
        thread: threading.Thread | None = None
        with self._lock:
            if self._stop_event is not None:
                self._stop_event.set()
                self._status = "stopping"
            thread = self._worker_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def request_shutdown(self) -> None:
        self.wait_for_stop(timeout=3.0)
        self._shutdown_event.set()
        if self._server is not None:
            threading.Thread(target=self._server.shutdown, daemon=True).start()


def _make_handler(controller: UiController) -> type[BaseHTTPRequestHandler]:
    class UiRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_bytes: bytes) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("请求体必须为 JSON 对象")
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                html_path = controller.get_ui_html_path()
                if not html_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未找到 UI 页面：{html_path}"})
                    return
                self._send_html(html_path.read_bytes())
                return

            if parsed.path == "/api/state":
                qs = parse_qs(parsed.query)
                since = int((qs.get("since") or ["0"])[0] or 0)
                options_raw = (qs.get("options") or [""])[0]
                options = json.loads(options_raw) if options_raw else None
                self._send_json(HTTPStatus.OK, controller.get_state(since_seq=since, options=options))
                return

            if parsed.path == "/api/feedback":
                self._send_json(HTTPStatus.OK, controller.get_feedback_text())
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            try:
                body = self._read_json_body()
                if parsed.path == "/api/config":
                    cfg = controller.update_config(body.get("config", body))
                    plan = controller.compute_plan(options=body.get("options"))
                    self._send_json(HTTPStatus.OK, {"config": cfg, "plan": plan})
                    return

                if parsed.path == "/api/plan":
                    plan = controller.compute_plan(
                        options=body.get("options"),
                        config_override=body.get("config"),
                    )
                    self._send_json(HTTPStatus.OK, {"plan": plan})
                    return

                if parsed.path == "/api/start":
                    res = controller.start_run(
                        options=body.get("options") or {},
                        config_patch=body.get("config"),
                    )
                    self._send_json(HTTPStatus.OK, res)
                    return

                if parsed.path == "/api/stop":
                    self._send_json(HTTPStatus.OK, controller.stop_run())
                    return

                if parsed.path == "/api/reset":
                    self._send_json(HTTPStatus.OK, controller.reset_progress(options=body.get("options")))
                    return

                if parsed.path == "/api/feedback":
                    res = controller.save_feedback_text(str(body.get("content") or ""))
                    self._send_json(HTTPStatus.OK, res)
                    return

                if parsed.path == "/api/shutdown":
                    self._send_json(HTTPStatus.OK, {"shutting_down": True})
                    controller.request_shutdown()
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return UiRequestHandler


def launch_web_ui(
    project_root: Path,
    config_path: Path,
    app_version: str = "V4（Windows 模块化统一版）",
    port: int = 0,
    browser_only: bool = False,
) -> int:
    """启动本地 Web UI 服务器并打开桌面 WebView 窗口（失败或指定 --browser-ui 时回退系统浏览器）。"""
    controller = UiController(
        project_root=project_root,
        config_path=config_path,
        app_version=app_version,
    )
    server = ThreadingHTTPServer(("127.0.0.1", max(0, int(port))), _make_handler(controller))
    controller.attach_server(server)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"

    server_thread = threading.Thread(target=server.serve_forever, name="wjx-webui-http", daemon=True)
    server_thread.start()
    print(f"🌐 WenjuanXing-AUTO {app_version} Web UI 已启动：{url}", flush=True)

    use_webview = not browser_only
    if use_webview:
        try:
            import webview

            window = webview.create_window(
                f"WenjuanXing-AUTO {app_version}",
                url,
                width=1200,
                height=840,
                min_size=(960, 680),
            )
            window.events.closing += lambda: controller.wait_for_stop(timeout=3.0)
            webview.start()
            controller.request_shutdown()
            server.server_close()
            return 0
        except Exception as exc:
            controller.append_log(f"⚠️ 桌面窗口初始化失败，自动改为浏览器打开：{exc}")
            print(f"⚠️ 桌面窗口初始化失败，改为系统浏览器打开：{exc}", flush=True)

    webbrowser.open(url)
    print("💡 已在浏览器打开控制台，按 Ctrl+C 或在页面点击「退出服务」可关闭程序。", flush=True)
    try:
        while not controller._shutdown_event.is_set():
            time.sleep(0.4)
    except KeyboardInterrupt:
        print("\n正在安全停止任务并关闭 Web UI 服务...", flush=True)
    finally:
        controller.request_shutdown()
        server.server_close()
    return 0
