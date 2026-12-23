"""核心运行编排器：以 SurveyRunner 类封装全部运行状态，串联配额、填表、提交校验与风控退避。"""

from __future__ import annotations

import asyncio
import random
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from .browser import BrowserManager
from .quota import QuotaPlan, QuotaStrategy
from .state import FeedbackPool, Logger, ProgressStore, get_resource_path

Q1_CHECKED_JS = """() => {
  const r = document.querySelector('#div1 input[type=radio]:checked');
  return r ? r.value : '';
}"""

VISIBLE_FIELDS_JS = (
    "() => [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null).length"
)

BAD_TOPICS_JS = """() => {
  const blocks = [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null);
  const bad = [];
  for (const b of blocks) {
    if (b.getAttribute('req') !== '1') continue;
    const radioInputs = [...b.querySelectorAll('input[type=radio]')].filter(inp => {
      const container = inp.closest('td, .ui-radio, .jqradiowrapper, tr');
      return container ? container.offsetParent !== null : inp.offsetParent !== null;
    });
    const radioGroups = new Map();
    for (const inp of radioInputs) {
      const name = inp.getAttribute('name') || '';
      if (!radioGroups.has(name)) radioGroups.set(name, []);
      radioGroups.get(name).push(inp);
    }
    if (radioGroups.size > 1) {
      const allRowsOk = [...radioGroups.values()].every(group => group.some(inp => inp.checked));
      if (!allRowsOk) bad.push(b.getAttribute('topic'));
      continue;
    }
    const rateNodes = [...b.querySelectorAll('a.rate-offlarge, a.rate-off, a.rate-onlarge, a.rate-on')]
      .filter(n => n.offsetParent !== null);
    if (rateNodes.length) {
      const rateRows = new Map();
      for (const node of rateNodes) {
        const row = node.closest('tr[tp="d"], tr, ul[tp="d"]') || b;
        if (!rateRows.has(row)) rateRows.set(row, []);
        rateRows.get(row).push(node);
      }
      const allRowsOk = [...rateRows.values()].every(
        rowRates => rowRates.some(n => /rate-on/.test(n.className || ''))
      );
      if (!allRowsOk) bad.push(b.getAttribute('topic'));
      continue;
    }
    const selects = [...b.querySelectorAll('select')].filter(n => n.offsetParent !== null);
    const texts = [...b.querySelectorAll('textarea, input[type=text]')]
      .filter(n => n.offsetParent !== null && !n.classList.contains('OtherText'));
    const hasChoice = b.querySelector(
      'input[type=radio], input[type=checkbox], a.rate-offlarge, a.rate-off, a.rate-onlarge, a.rate-on'
    );
    let ok = false;
    if (hasChoice) {
      ok = Boolean(
        b.querySelector('input[type=radio]:checked, input[type=checkbox]:checked') ||
        b.querySelector('a.rate-onlarge, a.rate-on')
      );
    } else if (selects.length) {
      ok = selects.every(s => {
        const cur = s.options[s.selectedIndex];
        return cur && !cur.disabled && cur.value && cur.value !== '0' && !/请选择/.test(cur.text || '');
      });
    } else if (texts.length) {
      ok = texts.every(t => (t.value || '').trim().length > 0);
    } else {
      ok = true;
    }
    if (!ok) bad.push(b.getAttribute('topic'));
  }
  return bad;
}"""

DETECT_CAPTCHA_JS = """() => {
    const visible = (e, minW, minH) => {
        if (!e) return false;
        const r = e.getBoundingClientRect();
        if (r.width < minW || r.height < minH) return false;
        const st = getComputedStyle(e);
        if (st.display === 'none' || st.visibility === 'hidden') return false;
        if (parseFloat(st.opacity || '1') < 0.05) return false;
        return true;
    };
    const ifr = [...document.querySelectorAll('iframe')]
        .find(e => visible(e, 150, 40) && /captcha|baxia|aliyun|verify/i.test(e.src || ''));
    if (ifr) return 'iframe:' + (ifr.src || '').slice(0, 90);
    const box = [...document.querySelectorAll('.baxia-dialog, .baxia-dialog-content, .nc-container, #aliyunCaptcha, .nc_scale')]
        .find(e => visible(e, 80, 20));
    if (box) return 'box:' + (box.id || box.className || '').slice(0, 60);
    const tit = document.querySelector('#captchaTit');
    if (tit && visible(tit, 10, 8)) return 'graphic:#captchaTit';
    const img = document.querySelector('#captcha img');
    if (img && visible(img, 40, 15)) return 'graphic:#captcha img';
    return '';
}"""

SUCCESS_WORDS = ("您的答卷已经提交", "提交成功", "问卷已提交", "答卷已提交")
FAIL_DIALOG_WORDS = (
    "请选择选项",
    "为必填",
    "不能为空",
    "请填写",
    "已经提交过",
    "已经填写过",
    "提交失败",
    "网络异常",
    "问卷已停止",
    "已达到上限",
    "不能重复填写",
)
FAIL_PAGE_WORDS = ("已经提交过", "已经填写过", "问卷已停止", "已达到上限", "不能重复填写")

CAPTCHA_SIGNS_MAIN = ("请完成安全验证", "点击开始智能验证", "请拖动滑块")
CAPTCHA_SIGNS_FRAME = (
    "请完成安全验证",
    "智能验证",
    "点击开始验证",
    "请按住滑块",
    "拖动滑块",
    "滑动验证",
    "完成验证",
    "请输入验证码",
)
CAPTCHA_BUTTONS = ("点击开始智能验证", "点击开始验证", "开始验证", "点击验证")
SECURITY_RETRY_SIGNS = (
    "需要安全校验，请重新提交",
    "需要安全验证，请重新提交",
    "安全校验后重新提交",
    "安全验证后重新提交",
)
SECURITY_CONFIRM_BUTTONS = ("确认", "确定", "知道了")


def _to_range(values: Any, default: tuple[float, float]) -> tuple[float, float]:
    if isinstance(values, (list, tuple)) and len(values) == 2:
        lo, hi = float(values[0]), float(values[1])
        return (lo, max(lo, hi))
    return default


class SurveyRunner:
    """问卷星自动填报主执行器（完全无全局变量）。"""

    def __init__(
        self,
        config: dict[str, Any],
        quota_plan: QuotaPlan,
        browser_manager: BrowserManager,
        progress_store: ProgressStore,
        feedback_pool: FeedbackPool,
        logger: Logger,
        project_root: Path,
        *,
        batch_size: int = 0,
        rest_seconds: int = 600,
        reset_progress: bool = False,
        wait_captcha_override: int | None = None,
        no_captcha: bool = False,
        app_version: str = "V4（Windows 模块化统一版）",
        stop_event: threading.Event | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.config = config
        self.app_version = app_version
        self.stop_event = stop_event
        self.on_progress = on_progress
        self.quota_plan = quota_plan
        self.quota_strategy = QuotaStrategy(
            plan=quota_plan.quota,
            mode=quota_plan.quota_mode,
            fixed_order=quota_plan.fixed_order,
        )
        self.browser_manager = browser_manager
        self.progress_store = progress_store
        self.feedback_pool = feedback_pool
        self.logger = logger
        self.project_root = project_root

        self.survey_url: str = str(config.get("SURVEY_URL") or "").strip()

        quota_cfg = config.get("quota", {})
        self.answer_text: dict[str, str] = dict(
            quota_cfg.get("answer_text") or {"yes": "请继续作答", "no": "感谢您的参与"}
        )
        self.answer_value: dict[str, str] = dict(
            quota_cfg.get("answer_value") or {"yes": "1", "no": "2"}
        )

        timing_cfg = config.get("timing", {})
        self.initial_read_seconds = _to_range(timing_cfg.get("initial_read_seconds"), (2.5, 6.0))
        self.final_review_seconds = _to_range(timing_cfg.get("final_review_seconds"), (3.0, 7.0))
        self.human_timing_ms: dict[str, Any] = dict(
            timing_cfg.get("human_timing_ms")
            or {
                "read_min": 650,
                "read_max": 1800,
                "click_min": 220,
                "click_max": 650,
                "text_key_min": 45,
                "text_key_max": 125,
                "pause_chance": 0.08,
                "pause_min": 1800,
                "pause_max": 4500,
            }
        )

        rc_cfg = config.get("retry_and_captcha", {})
        self.max_retry_per_survey: int = max(1, int(rc_cfg.get("max_retry_per_survey", 3)))
        self.max_attempt_factor: int = max(1, int(rc_cfg.get("max_attempt_factor", 6)))
        self.captcha_detect: bool = False if no_captcha else bool(rc_cfg.get("captcha_detect", True))
        raw_wait = (
            wait_captcha_override
            if wait_captcha_override is not None
            else rc_cfg.get("captcha_manual_wait", 180)
        )
        self.captcha_manual_wait: int = max(0, int(raw_wait))
        self.captcha_auto_kick: bool = bool(rc_cfg.get("captcha_auto_kick", True))
        self.captcha_give_up: int = max(1, int(rc_cfg.get("captcha_give_up", 3)))
        self.backoff_min_gap: float = max(1.0, float(rc_cfg.get("backoff_min_gap", 20.0)))
        self.cooldown_seconds: int = max(0, int(rc_cfg.get("cooldown_seconds", 600)))
        self.security_retry_limit: int = max(0, int(rc_cfg.get("security_retry_limit", 2)))
        self.security_retry_delay = _to_range(rc_cfg.get("security_retry_delay"), (12.0, 20.0))

        self.batch_size: int = max(0, int(batch_size or 0))
        self.rest_seconds: int = max(0, int(rest_seconds or 0))
        self.reset_progress: bool = bool(reset_progress)

        paths_cfg = config.get("paths", {})
        self.filler_js_path = get_resource_path(project_root, paths_cfg.get("filler_js", "assets/filler.js"))
        self.filler_js: str = self._load_filler_js()

        # 单份作答过程中的验证码触发次数（取代原版 _captcha_hits 全局变量）
        self._captcha_hits: int = 0

    def _is_stopped(self) -> bool:
        return bool(self.stop_event is not None and self.stop_event.is_set())

    async def _sleep_interruptible(self, seconds: float) -> bool:
        """可被 stop_event 中断的等待，返回 True 表示正常等完，False 表示收到停止信号。"""
        remaining = max(0.0, float(seconds))
        loop = asyncio.get_running_loop()
        end = loop.time() + remaining
        while True:
            if self._is_stopped():
                return False
            left = end - loop.time()
            if left <= 0:
                return True
            await asyncio.sleep(min(0.25, left))

    def _emit_progress(self, payload: dict[str, Any]) -> None:
        if self.on_progress is None:
            return
        try:
            self.on_progress(payload)
        except Exception:
            pass

    def _load_filler_js(self) -> str:
        if not self.filler_js_path.is_file():
            raise FileNotFoundError(f"未找到填表脚本：{self.filler_js_path}")
        source = self.filler_js_path.read_text(encoding="utf-8-sig").strip()
        if not source:
            raise ValueError(f"填表脚本内容为空：{self.filler_js_path}")
        return source.rstrip(";")

    @staticmethod
    def parse_answer_id(url: str) -> str:
        try:
            q = parse_qs(urlparse(url).query)
            return (q.get("joinactivity") or [""])[0]
        except Exception:
            return ""

    def print_plan(self) -> None:
        qp = self.quota_plan
        self.logger.log("=" * 60)
        self.logger.log(f"版本：WenjuanXing-AUTO {self.app_version}")
        self.logger.log(f"任务模式：{qp.run_mode}｜问卷：{self.survey_url}")
        self.logger.log(f"配额策略：{self.quota_strategy.describe()}")
        self.logger.log(
            f"第 1 题总目标：「是」{qp.total['yes']} 份 /「否」{qp.total['no']} 份"
            f"（合计 {sum(qp.total.values())} 份）"
        )
        if qp.run_mode == "正式" and (qp.already_submitted.get("yes") or qp.already_submitted.get("no")):
            self.logger.log(
                f"历史已提交：是 {qp.already_submitted.get('yes', 0)} / 否 {qp.already_submitted.get('no', 0)}"
                f" → 本次还需：是 {qp.quota['yes']} / 否 {qp.quota['no']}"
            )
        self.logger.log(f"本次要跑：是 {qp.quota['yes']} 份 / 否 {qp.quota['no']} 份（提交成功才计一份）")

        preview = self.quota_strategy.preview_sequence(qp.quota, limit=10)
        if preview:
            suffix = " ..." if sum(qp.quota.values()) > len(preview) else ""
            self.logger.log(f"投放顺序预览（前 {len(preview)} 份）：{' -> '.join(preview)}{suffix}")

        self.logger.log(
            f"份间间隔 {qp.gap[0]:.1f}~{qp.gap[1]:.1f} 秒｜验证码人工等待 {self.captcha_manual_wait} 秒"
            f"｜连续 {self.captcha_give_up} 次验证码触发冷却（{self.cooldown_seconds} 秒）"
        )
        ht = self.human_timing_ms
        self.logger.log(
            f"作答节奏：逐题阅读 {ht['read_min'] / 1000:.2f}~{ht['read_max'] / 1000:.2f} 秒"
            f"｜点击间隔 {ht['click_min'] / 1000:.2f}~{ht['click_max'] / 1000:.2f} 秒｜简答逐字输入｜随机停顿"
        )
        self.logger.log(
            f"运行环境：Windows ({sys.platform})｜浏览器：{self.browser_manager.browser_choice}"
            f"｜视口：{self.browser_manager.viewport_width}x{self.browser_manager.viewport_height}"
        )
        self.logger.log(
            f"验证码检测：{'关闭（--no-captcha）' if not self.captcha_detect else '开启（只认真实弹窗，普通问卷页不会误判）'}"
        )
        self.logger.log(f"代理策略：{self.browser_manager.proxy_manager.describe()}")
        self.logger.log(f"进度文件：{qp.state_path.name}｜填表脚本：{self.filler_js_path.name}")
        if self.batch_size > 0:
            self.logger.log(f"分批休息：每 {self.batch_size} 份休息 {self.rest_seconds} 秒")
        self.logger.log("=" * 60)

    async def detect_captcha(self, page: Any) -> str:
        if not self.captcha_detect:
            return ""
        try:
            detail = await page.evaluate(DETECT_CAPTCHA_JS)
            if detail:
                return detail
        except Exception:
            pass

        for fr in page.frames:
            try:
                text = await fr.evaluate(
                    "() => ((document.body && document.body.innerText) || '').replace(/\\s+/g, ' ')"
                )
            except Exception:
                continue
            if not text:
                continue
            if fr is page.main_frame:
                for w in CAPTCHA_SIGNS_MAIN:
                    if w in text:
                        return f"text:{w}"
            else:
                for w in CAPTCHA_SIGNS_FRAME:
                    if w in text:
                        return f"frame:{w}"
        return ""

    async def detect_security_retry(self, page: Any) -> str:
        if not self.captcha_detect:
            return ""
        for fr in page.frames:
            try:
                text = await fr.evaluate(
                    "() => ((document.body && document.body.innerText) || '').replace(/\\s+/g, ' ')"
                )
            except Exception:
                continue
            for sign in SECURITY_RETRY_SIGNS:
                if sign in (text or ""):
                    return sign
        return ""

    async def click_security_confirm(self, page: Any) -> bool:
        selectors = (
            "button",
            "a",
            "[role=button]",
            "input[type=button]",
            "input[type=submit]",
            ".layui-layer-btn0",
            ".weui-dialog__btn",
            ".wjxui-btn",
        )
        for fr in page.frames:
            for label in SECURITY_CONFIRM_BUTTONS:
                try:
                    exact = fr.get_by_text(label, exact=True)
                    count = await exact.count()
                    for i in range(count - 1, -1, -1):
                        item = exact.nth(i)
                        if await item.is_visible():
                            await item.click(timeout=2500)
                            return True
                except Exception:
                    continue
            for sel in selectors:
                try:
                    loc = fr.locator(sel)
                    count = min(await loc.count(), 60)
                    for i in range(count - 1, -1, -1):
                        item = loc.nth(i)
                        if not await item.is_visible():
                            continue
                        try:
                            label = (await item.inner_text()).strip()
                        except Exception:
                            label = ""
                        if not label:
                            label = ((await item.get_attribute("value")) or "").strip()
                        if label in SECURITY_CONFIRM_BUTTONS:
                            await item.click(timeout=2500)
                            return True
                except Exception:
                    continue
        return False

    async def handle_security_retry(self, page: Any, tag: str) -> bool:
        hit = await self.detect_security_retry(page)
        if not hit:
            return False
        self._captcha_hits += 1
        self.logger.log(f"{tag} 🛑 问卷星要求安全校验后重新提交（{hit}）")
        clicked = await self.click_security_confirm(page)
        if clicked:
            self.logger.log(f"{tag} ↳ 已关闭提示框")
        else:
            try:
                await page.bring_to_front()
            except Exception:
                pass
            self.logger.log(f"{tag} ⚠️ 没找到确认按钮，请手动点一下『确认』")

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 15
        while loop.time() < deadline:
            if not await self._sleep_interruptible(0.5):
                return False
            if not await self.detect_security_retry(page):
                delay = random.uniform(*self.security_retry_delay)
                self.logger.log(f"{tag} ⏳ 提示已关闭，等待 {delay:.1f} 秒后重新提交")
                return await self._sleep_interruptible(delay)
        self.logger.log(f"{tag} ⚠️ 安全校验提示仍未关闭，本份作废")
        return False

    async def kick_captcha(self, page: Any) -> bool:
        for fr in page.frames:
            for txt in CAPTCHA_BUTTONS:
                try:
                    loc = fr.locator(f"text={txt}")
                    if await loc.count():
                        await loc.first.click(timeout=1500)
                        return True
                except Exception:
                    continue
            for sel in (".nc_iconfont", "#nc_1_wrapper .btn_slide", ".baxia-dialog .btn"):
                try:
                    loc = fr.locator(sel)
                    if await loc.count():
                        await loc.first.click(timeout=1500)
                        return True
                except Exception:
                    continue
        return False

    async def handle_captcha(self, page: Any, tag: str, wait_seconds: int | None = None) -> bool:
        wait = self.captcha_manual_wait if wait_seconds is None else wait_seconds
        hit = await self.detect_captcha(page)
        if not hit:
            return False
        self._captcha_hits += 1
        self.logger.log(f"{tag} 🖐 命中问卷星安全验证（{hit}）")

        if self.captcha_auto_kick:
            for _ in range(3):
                if await self.kick_captcha(page):
                    self.logger.log(f"{tag} ↳ 已自动点开验证，请把滑块拖过去")
                    break
                await asyncio.sleep(0.8)

        try:
            await page.bring_to_front()
        except Exception:
            pass

        if wait <= 0:
            self.logger.log(f"{tag} ⚠️ 已配置为不等人工，本份作废")
            return False

        self.logger.log(f"{tag} ⏳ 请在弹出的窗口里完成验证，最多等 {wait} 秒（过了自动继续）…")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        while loop.time() < deadline:
            if not await self._sleep_interruptible(1.0):
                return False
            if not await self.detect_captcha(page):
                self.logger.log(f"{tag} ✓ 验证窗口已消失，继续提交")
                return True
        self.logger.log(f"{tag} ⚠️ {wait} 秒内没等到验证通过，本份作废")
        return False

    async def click_first_question(self, page: Any, want: str) -> bool:
        kw = self.answer_text[want]
        expect = self.answer_value[want]

        for attempt in range(1, 4):
            try:
                loc = page.locator("#div1 .ui-radio", has_text=kw).first
                if await loc.count():
                    await loc.scroll_into_view_if_needed(timeout=2000)
                    await loc.click(timeout=4000)
            except Exception as e:
                self.logger.log(f"   ⚠️ 第 1 题点击异常（第 {attempt}/3 次）: {e}")

            await asyncio.sleep(random.uniform(0.25, 0.55))
            try:
                if await page.evaluate(Q1_CHECKED_JS) == expect:
                    return True
            except Exception:
                pass

            try:
                await page.locator(f'#div1 .label[for="q1_{expect}"]').first.click(
                    timeout=2500, force=True
                )
                await asyncio.sleep(0.3)
                if await page.evaluate(Q1_CHECKED_JS) == expect:
                    return True
            except Exception:
                pass

        return False

    async def check_page_outcome(self, page: Any) -> tuple[str, str]:
        try:
            url = (page.url or "").lower()
        except Exception:
            url = ""
        if "completemobile" in url or "/join/complete" in url:
            return "success", self.parse_answer_id(page.url)

        try:
            info = await page.evaluate(
                """() => {
                    const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                    const isVisible = e => {
                        if (!e) return false;
                        const r = e.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) return false;
                        const st = getComputedStyle(e);
                        return st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0;
                    };
                    const errSel = '.errorMessage, .ValError, .layui-layer-content, .wjxui-dialog, .weui-dialog__bd';
                    const errText = [...document.querySelectorAll(errSel)]
                        .filter(isVisible)
                        .map(e => norm(e.innerText))
                        .filter(Boolean)
                        .join(' | ');
                    const bodyText = norm(document.body && document.body.innerText);
                    return { errText, bodyText };
                }"""
            )
        except Exception:
            info = {"errText": "", "bodyText": ""}

        body_text = info.get("bodyText") or ""
        err_text = info.get("errText") or ""
        if body_text and any(w in body_text for w in SUCCESS_WORDS):
            return "success", self.parse_answer_id(page.url)
        if err_text and any(w in err_text for w in FAIL_DIALOG_WORDS):
            return "fail", err_text[:80]
        if body_text and any(w in body_text for w in FAIL_PAGE_WORDS):
            return "fail", body_text[:80]
        return "pending", ""

    async def submit_and_confirm(self, page: Any, tag: str) -> tuple[bool, str]:
        loop = asyncio.get_running_loop()
        captcha_done = False
        security_retries = 0
        max_rounds = 2 + self.security_retry_limit

        for round_idx in range(1, max_rounds + 1):
            if round_idx > 1:
                status, detail = await self.check_page_outcome(page)
                if status == "success":
                    self.logger.log(f"{tag} ✅ 提交成功（答卷号 {detail or '未解析'}）")
                    return True, detail
                if status == "fail":
                    self.logger.log(f"{tag} ⚠️ 页面提示异常：{detail}")
                    return False, ""

            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            if round_idx == 1:
                review_wait = random.uniform(*self.final_review_seconds)
                self.logger.log(f"{tag} 👀 提交前复核 {review_wait:.1f} 秒")
            else:
                review_wait = random.uniform(1.5, 3.0)
            await asyncio.sleep(review_wait)

            btn = page.locator("#ctlNext")
            if not await btn.count():
                status, detail = await self.check_page_outcome(page)
                if status == "success":
                    self.logger.log(f"{tag} ✅ 提交成功（答卷号 {detail or '未解析'}）")
                    return True, detail
                if status == "fail":
                    self.logger.log(f"{tag} ⚠️ 页面提示异常：{detail}")
                    return False, ""
                self.logger.log(f"{tag} ⚠️ 找不到提交按钮 #ctlNext，本份作废")
                return False, ""

            try:
                await btn.first.click(force=True, timeout=8000)
            except Exception as e:
                self.logger.log(f"{tag} ⚠️ 点提交出错：{e}")
                return False, ""

            deadline = loop.time() + 45
            while loop.time() < deadline:
                status, detail = await self.check_page_outcome(page)
                if status == "success":
                    self.logger.log(f"{tag} ✅ 提交成功（答卷号 {detail or '未解析'}）")
                    return True, detail
                if status == "fail":
                    self.logger.log(f"{tag} ⚠️ 页面提示异常：{detail}")
                    return False, ""

                if await self.detect_security_retry(page):
                    security_retries += 1
                    if security_retries > self.security_retry_limit:
                        self.logger.log(
                            f"{tag} ⚠️ 连续 {security_retries} 次要求重新安全校验，停止重复提交"
                        )
                        return False, ""
                    if not await self.handle_security_retry(page, tag):
                        return False, ""
                    break

                if await self.detect_captcha(page):
                    if captcha_done:
                        self.logger.log(f"{tag} ⚠️ 验证刚过又弹一次，本份作废")
                        return False, ""
                    captcha_done = True
                    if not await self.handle_captcha(page, tag):
                        return False, ""
                    await asyncio.sleep(random.uniform(2.0, 4.0))
                    break

                await asyncio.sleep(0.5)
            else:
                self.logger.log(f"{tag} ⚠️ 提交后 45 秒没等到成功页")
                return False, ""

        self.logger.log(f"{tag} ⚠️ 验证/重提交轮次用尽，本份作废")
        return False, ""

    async def submit_one(self, browser: Any, want: str, tag: str) -> tuple[bool, str]:
        self._captcha_hits = 0
        context, page = await self.browser_manager.create_context_and_page(browser)
        try:
            await page.goto(self.survey_url, timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_selector("#div1", timeout=20000)
            initial_read = random.uniform(*self.initial_read_seconds)
            self.logger.log(f"{tag} 👀 浏览问卷说明 {initial_read:.1f} 秒")
            await page.wait_for_timeout(round(initial_read * 1000))

            if await self.detect_captcha(page):
                if not await self.handle_captcha(page, tag):
                    return False, ""

            if not await self.click_first_question(page, want):
                self.logger.log(f"{tag} ⚠️ 第 1 题没能选中「{self.answer_text[want]}」，本份作废")
                return False, ""

            used_texts = 0
            if want == "no":
                jumped = False
                for _ in range(8):
                    await asyncio.sleep(0.35)
                    try:
                        if await page.evaluate(VISIBLE_FIELDS_JS) <= 1:
                            jumped = True
                            break
                    except Exception:
                        pass
                if not jumped:
                    self.logger.log(f"{tag} ⚠️ 选「否」后没跳转到结束页，本份作废")
                    return False, ""
                await asyncio.sleep(random.uniform(1.5, 3.5))
                self.logger.log(f"{tag} 第 1 题＝否，已跳转到结束，准备提交")
            else:
                picked_feedback = self.feedback_pool.peek(10)
                fill_payload = {"feedback": picked_feedback, "timing": self.human_timing_ms}
                stat = await page.evaluate(self.filler_js, fill_payload)
                used_texts += int(stat.get("texts", 0))
                bad = await page.evaluate(BAD_TOPICS_JS)
                if bad:
                    await asyncio.sleep(0.3)
                    remaining_feedback = picked_feedback[used_texts:] or picked_feedback
                    stat2 = await page.evaluate(
                        self.filler_js,
                        {"feedback": remaining_feedback, "timing": self.human_timing_ms},
                    )
                    used_texts += int(stat2.get("texts", 0))
                    self.logger.log(f"{tag} 补填一轮：{stat2}")
                    bad = await page.evaluate(BAD_TOPICS_JS)
                if bad:
                    self.logger.log(f"{tag} ⚠️ 仍有必填题未答（题号 {bad}），本份作废")
                    return False, ""
                self.logger.log(
                    f"{tag} 第 1 题＝是，逐题作答完成（{stat['elapsedMs'] / 1000:.1f} 秒）：{stat}"
                )

            if await self.detect_captcha(page):
                if not await self.handle_captcha(page, tag):
                    return False, ""

            ok, rid = await self.submit_and_confirm(page, tag)
            if ok and used_texts > 0:
                self.feedback_pool.consume(used_texts)
            return ok, rid
        except Exception as e:
            self.logger.log(f"{tag} ⚠️ 本份出错: {e}")
            return False, ""
        finally:
            try:
                await context.close()
            except Exception:
                pass

    async def run(self, plan_only: bool = False) -> int:
        self.print_plan()
        if plan_only:
            return 0

        qp = self.quota_plan
        if self.reset_progress:
            if not self.progress_store.reset():
                self.logger.log(f"当前没有需要清空的进度文件：{qp.state_path.name}")

        if not self.survey_url.startswith(("http://", "https://")):
            self.logger.log(
                "❌ config.json 中的 SURVEY_URL 尚未填写有效的问卷链接（需以 http:// 或 https:// 开头）。"
            )
            return 1

        if sum(qp.quota.values()) == 0:
            self.logger.log("配额已经跑满，无需再跑。要重跑请加 --reset 或修改 config.json 的 already_submitted。")
            return 0

        if not self.feedback_pool.get_pool():
            self.logger.log("⚠️ 简答题答案池为空，请先检查 assets/简答题答案池.txt。")
            return 1

        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.logger.log("❌ 未安装 playwright 依赖，请执行：pip install -r requirements.txt")
            return 1

        loaded_state = (
            None
            if self.reset_progress
            else self.progress_store.load(
                self.survey_url,
                expected_quota=qp.quota if qp.is_ephemeral else None,
                allow_restart_if_done=qp.is_ephemeral,
            )
        )
        if loaded_state:
            done = {
                k: min(int(loaded_state.get("done", {}).get(k, 0)), qp.quota[k])
                for k in qp.quota
            }
            self.logger.log(f"发现进度文件，继续跑：已完成 是 {done['yes']} / 否 {done['no']}")
        else:
            done = {k: 0 for k in qp.quota}

        state: dict[str, Any] = {
            "url": self.survey_url,
            "quota_mode": qp.quota_mode,
            "quota": dict(qp.quota),
            "done": dict(done),
            "attempts": int((loaded_state or {}).get("attempts", 0)),
            "started": (loaded_state or {}).get("started") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "records": list((loaded_state or {}).get("records", [])),
        }

        remaining = {k: qp.quota[k] - done[k] for k in qp.quota}
        attempt_cap = max(10, sum(remaining.values()) * self.max_attempt_factor)
        t_start = time.time()
        submissions_this_run = 0
        attempts_this_run = 0
        captcha_streak = 0
        stopped_by_user = False

        def push_snapshot(status: str, current_answer: str = "", last_answer_id: str = "") -> None:
            used = time.time() - t_start
            avg = used / max(1, submissions_this_run)
            eta = avg * sum(remaining.values()) if submissions_this_run > 0 else 0.0
            self._emit_progress(
                {
                    "status": status,
                    "run_mode": qp.run_mode,
                    "quota_mode": qp.quota_mode,
                    "quota": dict(qp.quota),
                    "total": dict(qp.total),
                    "done": dict(done),
                    "remaining": dict(remaining),
                    "attempts": state["attempts"],
                    "submissions_this_run": submissions_this_run,
                    "elapsed_seconds": used,
                    "eta_seconds": eta,
                    "captcha_streak": captcha_streak,
                    "current_answer": current_answer,
                    "last_answer_id": last_answer_id,
                    "state_file": qp.state_path.name,
                }
            )

        push_snapshot("running")

        async with async_playwright() as playwright:
            browser = await self.browser_manager.launch(playwright)
            try:
                while sum(remaining.values()) > 0:
                    if self._is_stopped():
                        stopped_by_user = True
                        self.logger.log("⏹ 收到安全停止信号，正在保存进度并结束…")
                        break
                    if attempts_this_run >= attempt_cap:
                        self.logger.log(f"❌ 本次尝试次数达到上限 {attempt_cap}，停止。剩余配额：{remaining}")
                        break

                    answer = self.quota_strategy.pick_next(remaining)
                    if answer is None:
                        break

                    ok, rid = False, ""
                    for retry_idx in range(1, self.max_retry_per_survey + 1):
                        if self._is_stopped():
                            stopped_by_user = True
                            break
                        attempts_this_run += 1
                        state["attempts"] += 1
                        finished = sum(done.values())
                        tag = (
                            f"[{finished}/{sum(qp.quota.values())}｜第 {state['attempts']} 次尝试"
                            f"｜重试 {retry_idx}/{self.max_retry_per_survey}｜目标={answer}]"
                        )
                        push_snapshot("running", current_answer=answer)
                        ok, rid = await self.submit_one(browser, answer, tag)
                        if ok:
                            break
                        if self._is_stopped():
                            stopped_by_user = True
                            break
                        if retry_idx < self.max_retry_per_survey:
                            self.logger.log(f"   ↻ 本份未成功，不占配额，重试同一种选择「{answer}」")
                            retry_wait = (
                                random.uniform(25.0, 45.0)
                                if self._captcha_hits
                                else random.uniform(5.0, 8.0)
                            )
                            self.logger.log(f"   ↳ 重试前等待 {retry_wait:.1f} 秒")
                            if not await self._sleep_interruptible(retry_wait):
                                stopped_by_user = True
                                break

                    if stopped_by_user:
                        self.logger.log("⏹ 收到安全停止信号，正在保存进度并结束…")
                        break

                    if not ok:
                        self.logger.log(
                            f"❌ 「{answer}」连续 {self.max_retry_per_survey} 次未成功：可能是选项文字变了、"
                            f"被频控或验证码一直没过。已停止，进度已保存。"
                        )
                        self.logger.log(f"   当前剩余配额：{remaining}")
                        self.logger.log(
                            "   处理建议：① 暂停一段时间后只开一个脚本；② 加 --slow 降速；"
                            "③ 加 --wait-captcha 300 或启用 --rotating-proxy 切换出口 IP。"
                        )
                        self.progress_store.save(state)
                        break

                    done[answer] += 1
                    remaining[answer] -= 1
                    submissions_this_run += 1
                    state["done"] = dict(done)
                    state["records"].append(
                        {
                            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "answer": answer,
                            "answer_id": rid,
                            "captcha": self._captcha_hits,
                        }
                    )
                    self.progress_store.save(state)

                    used = time.time() - t_start
                    avg = used / max(1, submissions_this_run)
                    eta = avg * sum(remaining.values())
                    self.logger.log(
                        f"📊 进度：是 {done['yes']}/{qp.quota['yes']}｜否 {done['no']}/{qp.quota['no']}"
                        f"｜已耗时 {used / 60:.1f} 分钟｜预计剩余 {eta / 60:.1f} 分钟"
                    )
                    push_snapshot("running", current_answer=answer, last_answer_id=rid)

                    if self._captcha_hits:
                        captcha_streak += 1
                        if captcha_streak >= self.captcha_give_up:
                            self.logger.log(
                                f"⛔ 连续 {captcha_streak} 份都撞验证码，判定已被问卷星按 IP 频控。"
                            )
                            self.logger.log(
                                f"   冷却 {self.cooldown_seconds} 秒；期间不要重复启动脚本，"
                                "后续可改用 --slow 慢速模式或 --rotating-proxy。"
                            )
                            if not await self._sleep_interruptible(self.cooldown_seconds):
                                stopped_by_user = True
                                self.logger.log("⏹ 冷却期间收到安全停止信号，已保存进度并结束。")
                                break
                            captcha_streak = 0
                    else:
                        captcha_streak = 0

                    if sum(remaining.values()) > 0:
                        if self.batch_size > 0 and submissions_this_run % self.batch_size == 0:
                            self.logger.log(
                                f"☕ 已跑 {submissions_this_run} 份，按 --batch 休息 {self.rest_seconds} 秒降频…"
                            )
                            if not await self._sleep_interruptible(self.rest_seconds):
                                stopped_by_user = True
                                self.logger.log("⏹ 批次休息期间收到安全停止信号，已保存进度并结束。")
                                break
                        else:
                            wait = random.uniform(*qp.gap)
                            if captcha_streak:
                                wait = max(wait, self.backoff_min_gap * (2 ** (captcha_streak - 1)))
                            wait = min(wait, 60.0)
                            if not await self._sleep_interruptible(wait):
                                stopped_by_user = True
                                self.logger.log("⏹ 等待间隔期间收到安全停止信号，已保存进度并结束。")
                                break
            finally:
                try:
                    await browser.close()
                except Exception:
                    pass

        self.progress_store.save(state)
        final_status = "stopped" if stopped_by_user else ("completed" if done == qp.quota else "finished")
        push_snapshot(final_status)
        done_sum = sum(done.values())
        self.logger.log("=" * 60)
        self.logger.log(
            f"🎉 任务结束：本次成功 {submissions_this_run} 份，累计 {done_sum} 份"
            f"（目标：是 {qp.quota['yes']} / 否 {qp.quota['no']}）"
        )
        self.logger.log(f"第 1 题实际分布：是 {done['yes']} 份 / 否 {done['no']} 份")
        if done == qp.quota:
            self.logger.log("✅ 配额已精确达成。")
        else:
            self.logger.log(f"⚠️ 未打满，剩余配额：{remaining}")
            self.logger.log("   直接重新运行本脚本会自动续跑补齐；要重新计数加 --reset。")
        return 0
