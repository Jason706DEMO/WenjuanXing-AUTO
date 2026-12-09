"""Windows 浏览器探测回退、反检测脚本注入与代理轮换管理（支持无代理 / 静态代理 / 动态轮换）。"""

from __future__ import annotations

import asyncio
import random
import urllib.parse
from typing import Any

from .state import Logger

ANTI_DETECT_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
try { Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']}); } catch (e) {}
"""

DEFAULT_LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled"]
VALID_BROWSERS = ("auto", "msedge", "chrome", "chromium")


class ProxyManager:
    """统一代理管理器：支持无代理、固定代理、Clash 策略组随机切节点、HTTP IP 池 API 提取。"""

    def __init__(
        self,
        proxy_config: dict[str, Any],
        logger: Logger,
        cli_proxy: str | None = None,
        cli_rotating: bool = False,
    ):
        self.logger = logger
        rotating_cfg = proxy_config.get("rotating") or {}
        static_cfg = str(proxy_config.get("static_proxy") or "").strip()

        self.provider: str = str(rotating_cfg.get("provider") or "clash").strip().lower()
        self.clash_proxy_port: int = int(rotating_cfg.get("clash_proxy_port", 7897))
        self.clash_api_url: str = str(rotating_cfg.get("clash_api_url") or "http://127.0.0.1:9097").rstrip("/")
        self.clash_secret: str = str(rotating_cfg.get("clash_secret") or "")
        self.proxy_group_name: str = str(rotating_cfg.get("proxy_group_name") or "节点选择")
        self.exclude_keywords: list[str] = list(
            rotating_cfg.get("exclude_keywords")
            or ["自动选择", "故障转移", "DIRECT", "REJECT", "剩余流量", "套餐到期", "官网", "网址"]
        )
        self.api_extract_url: str = str(rotating_cfg.get("api_extract_url") or "").strip()
        self.proxy_scheme: str = str(rotating_cfg.get("proxy_scheme") or "http").strip()
        self.switch_delay_seconds: float = max(0.0, float(rotating_cfg.get("switch_delay_seconds", 1.0)))
        self.request_timeout: float = max(1.0, float(rotating_cfg.get("request_timeout", 5.0)))

        self._last_clash_node: str | None = None
        self._extracted_pool: list[str] = []

        if cli_rotating:
            self.mode = "rotating"
            self.static_proxy = ""
        elif cli_proxy is not None:
            cleaned = cli_proxy.strip()
            self.mode = "static" if cleaned else "none"
            self.static_proxy = cleaned
        elif bool(rotating_cfg.get("enabled", False)):
            self.mode = "rotating"
            self.static_proxy = ""
        elif static_cfg:
            self.mode = "static"
            self.static_proxy = static_cfg
        else:
            self.mode = "none"
            self.static_proxy = ""

    def describe(self) -> str:
        if self.mode == "static":
            return f"静态代理：{self.static_proxy}（每份新建上下文均走此代理）"
        if self.mode == "rotating":
            if self.provider == "api":
                target = self.api_extract_url or "未配置 api_extract_url"
                return f"动态轮换代理（IP 池 API：{target}）"
            return (
                f"动态轮换代理（Clash API：{self.clash_api_url}｜"
                f"策略组：{self.proxy_group_name}｜端口：{self.clash_proxy_port}）"
            )
        return "无代理（直连本机网络）"

    def _normalize_server(self, raw: str) -> str:
        text = raw.strip()
        if not text:
            return ""
        if "://" in text:
            return text
        return f"{self.proxy_scheme}://{text}"

    def _switch_random_clash_node(self) -> tuple[bool, str]:
        """调用 Clash 外部控制 API 自动识别策略组并随机切换一个可用节点。"""
        try:
            import requests
        except ImportError:
            self.logger.log("⚠️ 代理轮换模式需要 requests 依赖，请执行：pip install requests")
            return False, ""

        headers = {"Authorization": f"Bearer {self.clash_secret}"} if self.clash_secret else {}
        try:
            all_res = requests.get(
                f"{self.clash_api_url}/proxies",
                headers=headers,
                timeout=self.request_timeout,
            )
            all_res.raise_for_status()
            proxies_data = all_res.json().get("proxies", {})

            target_group = None
            if self.proxy_group_name in proxies_data:
                target_group = self.proxy_group_name
            else:
                for name, info in proxies_data.items():
                    if info.get("type") == "Selector" and (
                        "节点选择" in name or "PROXY" in name.upper() or "SELECT" in name.upper()
                    ):
                        target_group = name
                        break

            if not target_group:
                selector_groups = [k for k, v in proxies_data.items() if v.get("type") == "Selector"]
                self.logger.log(f"⚠️ 未自动匹配到主策略组，当前可用的选择组有: {selector_groups}")
                return False, ""

            all_nodes = proxies_data[target_group].get("all", [])
            valid_nodes = [n for n in all_nodes if not any(k in n for k in self.exclude_keywords)]
            if not valid_nodes:
                self.logger.log(f"⚠️ 策略组【{target_group}】下未找到可用节点")
                return False, ""

            candidates = [n for n in valid_nodes if n != self._last_clash_node] or valid_nodes
            target_node = random.choice(candidates)
            encoded_group = urllib.parse.quote(target_group, safe="")
            put_res = requests.put(
                f"{self.clash_api_url}/proxies/{encoded_group}",
                headers=headers,
                json={"name": target_node},
                timeout=self.request_timeout,
            )
            if put_res.status_code in (200, 204):
                self._last_clash_node = target_node
                self.logger.log(f"🌐 已将 Clash 策略组【{target_group}】切换为：【{target_node}】")
                return True, target_node

            self.logger.log(f"⚠️ 切换 Clash 节点返回异常状态码: {put_res.status_code}")
            return False, ""
        except Exception as e:
            self.logger.log(f"⚠️ 切换 Clash 节点失败: {e}")
            return False, ""

    def _extract_proxy_from_api(self) -> str:
        """从第三方 IP 池提取接口获取下一个可用代理地址。"""
        if self._extracted_pool:
            return self._extracted_pool.pop(0)

        if not self.api_extract_url:
            self.logger.log("⚠️ 动态轮换代理配置为 api 模式，但未填写 api_extract_url")
            return ""

        try:
            import requests
        except ImportError:
            self.logger.log("⚠️ 代理轮换模式需要 requests 依赖，请执行：pip install requests")
            return ""

        try:
            res = requests.get(self.api_extract_url, timeout=self.request_timeout)
            res.raise_for_status()
            extracted: list[str] = []

            content_type = (res.headers.get("Content-Type") or "").lower()
            body = res.text.strip()
            if "json" in content_type or body.startswith(("{", "[")):
                payload = res.json()
                items = payload if isinstance(payload, list) else payload.get("data", payload)
                if isinstance(items, dict):
                    items = [items]
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, str):
                            srv = self._normalize_server(item)
                            if srv:
                                extracted.append(srv)
                        elif isinstance(item, dict):
                            raw = item.get("proxy") or item.get("server")
                            if raw:
                                srv = self._normalize_server(str(raw))
                            elif item.get("ip") and item.get("port"):
                                srv = self._normalize_server(f"{item['ip']}:{item['port']}")
                            else:
                                srv = ""
                            if srv:
                                extracted.append(srv)
            else:
                for line in body.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and ":" in line:
                        srv = self._normalize_server(line)
                        if srv:
                            extracted.append(srv)

            if not extracted:
                self.logger.log("⚠️ IP 池接口未返回有效代理地址")
                return ""

            random.shuffle(extracted)
            picked = extracted.pop(0)
            self._extracted_pool.extend(extracted)
            self.logger.log(f"🌐 已从 IP 池提取代理：{picked}")
            return picked
        except Exception as e:
            self.logger.log(f"⚠️ 从 IP 池提取代理失败: {e}")
            return ""

    async def prepare_proxy(self) -> dict[str, str] | None:
        """为单次问卷作答准备 Playwright proxy 参数。"""
        if self.mode == "none":
            return None
        if self.mode == "static":
            return {"server": self.static_proxy}

        if self.provider == "api":
            server = await asyncio.to_thread(self._extract_proxy_from_api)
            if not server:
                return None
            if self.switch_delay_seconds > 0:
                await asyncio.sleep(self.switch_delay_seconds)
            return {"server": server}

        # 默认使用 V3 的 Clash 节点随机切换模式
        switched, _ = await asyncio.to_thread(self._switch_random_clash_node)
        if switched and self.switch_delay_seconds > 0:
            await asyncio.sleep(self.switch_delay_seconds)
        return {"server": f"http://127.0.0.1:{self.clash_proxy_port}"}


class BrowserManager:
    """Windows 浏览器探测启动与上下文创建管理器（探测顺序：msedge -> chrome -> chromium）。"""

    def __init__(
        self,
        browser_config: dict[str, Any],
        proxy_manager: ProxyManager,
        logger: Logger,
        cli_browser: str | None = None,
        cli_height: int | None = None,
    ):
        self.logger = logger
        self.proxy_manager = proxy_manager

        choice = (cli_browser or browser_config.get("channel") or "auto").strip().lower()
        if choice not in VALID_BROWSERS:
            raise ValueError(f"不支持的浏览器选项：{choice!r}，可选：{', '.join(VALID_BROWSERS)}")
        self.browser_choice = choice

        self.viewport_width = max(800, int(browser_config.get("viewport_width", 1280)))
        raw_height = cli_height if cli_height is not None else browser_config.get("viewport_height", 900)
        self.viewport_height = max(600, int(raw_height))
        self.user_agent = str(browser_config.get("user_agent") or "").strip()
        self.locale = str(browser_config.get("locale") or "zh-CN")
        self.timezone_id = str(browser_config.get("timezone_id") or "Asia/Shanghai")
        self.launch_args = list(browser_config.get("launch_args") or DEFAULT_LAUNCH_ARGS)

    def get_candidates(self) -> list[tuple[str | None, str]]:
        """返回 Windows 下的浏览器启动候选顺序。"""
        if self.browser_choice == "auto":
            return [
                ("msedge", "Microsoft Edge"),
                ("chrome", "Google Chrome"),
                (None, "Playwright Chromium"),
            ]
        if self.browser_choice == "chromium":
            return [(None, "Playwright Chromium")]
        label = "Google Chrome" if self.browser_choice == "chrome" else "Microsoft Edge"
        return [(self.browser_choice, label)]

    async def launch(self, playwright: Any) -> Any:
        errors: list[str] = []
        for channel, label in self.get_candidates():
            launch_kwargs: dict[str, Any] = {"headless": False, "args": self.launch_args}
            if channel:
                launch_kwargs["channel"] = channel
            try:
                browser = await playwright.chromium.launch(**launch_kwargs)
                self.logger.log(f"🌐 已启动浏览器：{label}")
                return browser
            except Exception as e:
                errors.append(f"{label}: {e}")

        self.logger.log("❌ 无法启动任何可用浏览器：")
        for err in errors:
            self.logger.log(f"   - {err}")
        self.logger.log("💡 请安装 Microsoft Edge / Google Chrome，或执行：python -m playwright install chromium")
        raise RuntimeError("未找到可用的浏览器")

    async def create_context_and_page(self, browser: Any) -> tuple[Any, Any]:
        """创建隔离浏览器上下文与页面，自动注入代理和反检测脚本。"""
        ctx_kwargs: dict[str, Any] = {
            "viewport": {
                "width": self.viewport_width + random.choice([0, 4, 8]),
                "height": self.viewport_height,
            },
            "locale": self.locale,
            "timezone_id": self.timezone_id,
        }
        if self.user_agent:
            ctx_kwargs["user_agent"] = self.user_agent

        proxy = await self.proxy_manager.prepare_proxy()
        if proxy:
            ctx_kwargs["proxy"] = proxy

        context = await browser.new_context(**ctx_kwargs)
        page = await context.new_page()
        try:
            await page.add_init_script(ANTI_DETECT_INIT_SCRIPT)
        except Exception:
            pass
        return context, page
