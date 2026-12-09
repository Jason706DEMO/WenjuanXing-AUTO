import argparse
import asyncio
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime

try:
    from playwright.async_api import async_playwright
except ImportError:
    print("❌ 未安装 playwright 依赖。")
    if sys.platform == "darwin":
        print("macOS 安装建议（在终端执行）：")
        print("  python3 -m venv .venv && source .venv/bin/activate")
        print("  pip install playwright")
        print("  python3 -m playwright install chromium  # 若本机已装 Chrome 可跳过此步")
    else:
        print("安装命令：pip install playwright")
    sys.exit(1)

IS_MACOS = sys.platform == "darwin"
VIEWPORT_HEIGHT = 760 if IS_MACOS else 900

SURVEY_URL = "URL"

TARGET_YES = 230
TARGET_NO = 50

ALREADY_SUBMITTED = {"yes": 8, "no": 3}

TEST_PLAN = {"yes": 1, "no": 1}

ANSWER_TEXT = {"yes": "请继续作答", "no": "感谢您的参与"}
ANSWER_VALUE = {"yes": "1", "no": "2"}

MAX_RETRY_PER_SURVEY = 3

MAX_ATTEMPT_FACTOR = 6

CAPTCHA_MANUAL_WAIT = 180

CAPTCHA_AUTO_KICK = True

CAPTCHA_GIVE_UP = 3

BACKOFF_MIN_GAP = 20.0

COOLDOWN_SECONDS = 600

GAP_PRODUCTION = (8.0, 15.0)
GAP_SLOW = (20.0, 35.0)
GAP_TEST = (0.8, 1.5)

SECURITY_RETRY_LIMIT = 2
SECURITY_RETRY_DELAY = (12.0, 20.0)

INITIAL_READ_SECONDS = (2.5, 6.0)
FINAL_REVIEW_SECONDS = (3.0, 7.0)
HUMAN_TIMING_MS = {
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

HERE = os.path.dirname(os.path.abspath(__file__))
FEEDBACK_FILE = os.path.join(HERE, "简答题答案池.txt")
STATE_FILE = os.path.join(HERE, "运行进度.json")
STATE_CUSTOM_FILE = os.path.join(HERE, "运行进度_自定义.json")
STATE_TEST_FILE = os.path.join(HERE, "运行进度_测试.json")
LOG_FILE = os.path.join(HERE, "运行日志.txt")
LOCK_FILE = os.path.join(HERE, "运行中.lock")

FEEDBACK_POOL = [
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

FEEDBACK_NO_REPEAT = True

# 留空以使用 Edge 原生 UA，避免与 Sec-Ch-Ua 请求头版本不一致
UA = ""

LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled"]
INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
try { Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']}); } catch (e) {}
"""

PROXY_SERVER = ""

_pool_cache = None
_feedback_bag = []
_captcha_hits = 0
_instance_lock_handle = None


def notify_user(title, message):
    """在 macOS 上通过系统通知 + 提示音提醒人工介入，非阻塞且失败静默。"""
    if not IS_MACOS:
        return
    try:
        safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{safe_msg}" with title "{safe_title}" sound name "Glass"'
        subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


async def launch_browser(p, browser_choice="auto"):
    """按系统自动探测可用浏览器并依次回退，兼容 macOS 与 Windows。"""
    if browser_choice == "auto":
        if IS_MACOS:
            candidates = [("chrome", "Google Chrome"), ("msedge", "Microsoft Edge"), (None, "Playwright Chromium")]
        else:
            candidates = [("msedge", "Microsoft Edge"), ("chrome", "Google Chrome"), (None, "Playwright Chromium")]
    elif browser_choice == "chromium":
        candidates = [(None, "Playwright Chromium")]
    else:
        label = "Google Chrome" if browser_choice == "chrome" else "Microsoft Edge"
        candidates = [(browser_choice, label)]

    errors = []
    for channel, label in candidates:
        launch_kwargs = {"headless": False, "args": LAUNCH_ARGS}
        if channel:
            launch_kwargs["channel"] = channel
        try:
            browser = await p.chromium.launch(**launch_kwargs)
            log(f"🌐 已启动浏览器：{label}")
            return browser
        except Exception as e:
            errors.append(f"{label}: {e}")

    log("❌ 无法启动任何可用浏览器：")
    for err in errors:
        log(f"   - {err}")
    if IS_MACOS:
        log("💡 macOS 请安装 Google Chrome，或在终端执行：python3 -m playwright install chromium")
    else:
        log("💡 请安装 Edge / Chrome，或执行：python -m playwright install chromium")
    raise RuntimeError("未找到可用的浏览器")


def log(msg):
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        safe_line = line.encode(encoding, errors="replace").decode(encoding, errors="replace")
        print(safe_line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def acquire_instance_lock():
    """阻止同一个脚本同时跑多个实例；进程退出后系统会自动释放文件锁。"""
    global _instance_lock_handle
    handle = None
    try:
        handle = open(LOCK_FILE, "a+b")
        if os.path.getsize(LOCK_FILE) == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        _instance_lock_handle = handle
        return True
    except (OSError, IOError):
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        return False


def release_instance_lock():
    global _instance_lock_handle
    handle = _instance_lock_handle
    _instance_lock_handle = None
    if handle is None:
        return
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        handle.close()
    except Exception:
        pass


def get_feedback_pool():
    global _pool_cache
    if _pool_cache is not None:
        return _pool_cache

    pool = []
    try:
        candidates = [FEEDBACK_FILE, os.path.join(os.path.dirname(HERE), "assets", "简答题答案池.txt")]
        target_file = next((p for p in candidates if p and os.path.isfile(p)), "")
        if target_file:
            with open(target_file, "r", encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        pool.append(line)
            if pool:
                log(f"已从 {os.path.basename(target_file)} 读取 {len(pool)} 条简答题答案")
    except Exception as e:
        log(f"读取答案文件失败，改用内置答案池: {e}")

    if not pool:
        pool = [t.strip() for t in FEEDBACK_POOL if t and t.strip()]
        if pool:
            log(f"已使用内置答案池，共 {len(pool)} 条简答题答案")

    _pool_cache = pool
    return _pool_cache


def _ensure_feedback_bag(min_size):
    global _feedback_bag
    pool = get_feedback_pool()
    if not pool:
        return
    while len(_feedback_bag) < min_size:
        batch = list(pool)
        random.shuffle(batch)
        _feedback_bag = batch + _feedback_bag


def peek_feedback_texts(count):
    pool = get_feedback_pool()
    need = max(1, int(count))
    if not pool:
        return ["FEEDBACK_TEXT_PLACEHOLDER"]
    if not FEEDBACK_NO_REPEAT or len(pool) == 1:
        return [random.choice(pool) for _ in range(need)]
    _ensure_feedback_bag(need)
    return [_feedback_bag[-1 - i] for i in range(need)]


def consume_feedback_texts(used):
    global _feedback_bag
    pool = get_feedback_pool()
    if not pool or not FEEDBACK_NO_REPEAT or len(pool) == 1 or used <= 0:
        return
    del _feedback_bag[-min(int(used), len(_feedback_bag)):]


def pick_feedback_text():
    text = peek_feedback_texts(1)[0]
    consume_feedback_texts(1)
    return text


def pick_next_answer(remaining, plan):
    live = {k: v for k, v in remaining.items() if v > 0}
    if not live:
        return None
    left = sum(live.values())
    total = sum(plan.values()) or 1
    return max(live, key=lambda k: live[k] / left - plan[k] / total)

Q1_CHECKED_JS = """() => {
  const r = document.querySelector('#div1 input[type=radio]:checked');
  return r ? r.value : '';
}"""

VISIBLE_FIELDS_JS = """() => [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null).length"""

FILL_ALL_JS = r"""async ({feedback, timing}) => {
  const stat = {rates: 0, checks: 0, radios: 0, selects: 0, texts: 0, otherSkipped: 0,
                answered: 0, elapsedMs: 0};
  const blocks = [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null);
  const started = performance.now();
  const sleep = ms => new Promise(resolve => setTimeout(resolve, Math.max(0, ms)));
  const between = (lo, hi) => lo + Math.random() * Math.max(0, hi - lo);
  const pause = (lo, hi) => sleep(between(lo, hi));
  const shuffle = arr => {
    const a = [...arr];
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  };

  const readQuestion = async b => {
    try { b.scrollIntoView({behavior: 'smooth', block: 'center'}); } catch (_) {}
    await pause(timing.read_min, timing.read_max);
    if (Math.random() < timing.pause_chance) {
      await pause(timing.pause_min, timing.pause_max);
    }
  };

  const afterClick = () => pause(timing.click_min, timing.click_max);
  let textIdx = 0;

  for (const b of blocks) {
    if (b.getAttribute('topic') === '1') continue;          // 第 1 题由配额逻辑处理

    const rates = [...b.querySelectorAll('a.rate-offlarge')].filter(n => n.offsetParent !== null);
    if (rates.length) {
      if (!rates.some(n => /rate-on/.test(n.className || ''))) {
        await readQuestion(b);
        rates[Math.floor(Math.random() * rates.length)].click();
        stat.rates++;
        stat.answered++;
        await afterClick();
      }
      continue;
    }

    const boxes = [...b.querySelectorAll('.ui-checkbox')].filter(n => n.offsetParent !== null);
    if (boxes.length) {
      const usable = boxes.filter(x => {
        const inp = x.querySelector('input[type=checkbox]');
        return inp && !inp.getAttribute('rel') && !x.querySelector('input.OtherText');
      });
      stat.otherSkipped += boxes.length - usable.length;
      if (!boxes.some(x => { const i = x.querySelector('input[type=checkbox]'); return i && i.checked; })) {
        await readQuestion(b);
        const pool = usable.length ? usable : boxes;
        const n = Math.min(pool.length, 1 + Math.floor(Math.random() * 3));
        const idx = shuffle([...pool.keys()]).slice(0, n);
        for (const i of idx) {
          const a = pool[i].querySelector('a.jqcheck');
          if (a) {
            a.click();
            stat.checks++;
            await afterClick();
          }
        }
        stat.answered++;
      }
      continue;
    }

    const selects = [...b.querySelectorAll('select')].filter(n => n.offsetParent !== null);
    if (selects.length && !b.querySelector('input[type=radio], input[type=checkbox]')) {
      for (const s of selects) {
        const isValidOpt = o => o && !o.disabled && o.value && o.value !== '0' && !/请选择/.test(o.text || '');
        const curOpt = s.options[s.selectedIndex];
        const opts = [...s.options].filter(isValidOpt);
        if (opts.length && !isValidOpt(curOpt)) {
          await readQuestion(b);
          const chosen = opts[Math.floor(Math.random() * opts.length)];
          s.value = chosen.value;
          s.dispatchEvent(new Event('change', {bubbles: true}));
          stat.selects++;
          stat.answered++;
          await afterClick();
        }
      }
      continue;
    }

    const ts = [...b.querySelectorAll('textarea, input[type=text]')]
      .filter(n => n.offsetParent !== null && !n.classList.contains('OtherText'));
    if (ts.length && !b.querySelector('input[type=radio], input[type=checkbox]')) {
      for (const t of ts) {
        if (!(t.value || '').trim()) {
          await readQuestion(b);
          const answer = (feedback.length ? feedback[textIdx % feedback.length] : '') || '';
          textIdx++;
          t.focus();
          t.value = '';
          for (const ch of answer) {
            t.value += ch;
            t.dispatchEvent(new Event('input', {bubbles: true}));
            await pause(timing.text_key_min, timing.text_key_max);
          }
          t.dispatchEvent(new Event('change', {bubbles: true}));
          t.dispatchEvent(new Event('blur', {bubbles: true}));
          stat.texts++;
          stat.answered++;
          await afterClick();
        }
      }
      continue;
    }

    const radioInputs = [...b.querySelectorAll('input[type=radio]')].filter(inp => {
      const container = inp.closest('td, .ui-radio, .jqradiowrapper, tr');
      return container ? container.offsetParent !== null : inp.offsetParent !== null;
    });
    const radioGroups = new Map();
    for (const inp of radioInputs) {
      const name = inp.getAttribute('name') || '';
      if (!radioGroups.has(name)) radioGroups.set(name, []);
      const container = inp.closest('td, .ui-radio, .jqradiowrapper');
      const target = (container && container.querySelector('a.jqradio')) || inp;
      radioGroups.get(name).push({inp, target});
    }
    if (radioGroups.size > 1) {
      let rowAnswered = false;
      for (const group of radioGroups.values()) {
        if (group.some(g => g.inp.checked)) continue;
        const pick = group[Math.floor(Math.random() * group.length)];
        await readQuestion(pick.target.closest('tr') || b);
        pick.target.click();
        stat.radios++;
        rowAnswered = true;
        await afterClick();
      }
      if (rowAnswered) stat.answered++;
      continue;
    }

    const rs = [...b.querySelectorAll('a.jqradio')].filter(n => n.offsetParent !== null);
    if (rs.length && !b.querySelector('input[type=radio]:checked')) {
      await readQuestion(b);
      rs[Math.floor(Math.random() * rs.length)].click();
      stat.radios++;
      stat.answered++;
      await afterClick();
    }
  }
  stat.elapsedMs = Math.round(performance.now() - started);
  return stat;
}"""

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

SUCCESS_WORDS = ("您的答卷已经提交", "提交成功", "问卷已提交", "答卷已提交")
FAIL_DIALOG_WORDS = ("请选择选项", "为必填", "不能为空", "请填写", "已经提交过", "已经填写过",
                     "提交失败", "网络异常", "问卷已停止", "已达到上限", "不能重复填写")
FAIL_PAGE_WORDS = ("已经提交过", "已经填写过", "问卷已停止", "已达到上限", "不能重复填写")

CAPTCHA_SIGNS_MAIN = ("请完成安全验证", "点击开始智能验证", "请拖动滑块")
CAPTCHA_SIGNS_FRAME = ("请完成安全验证", "智能验证", "点击开始验证", "请按住滑块",
                       "拖动滑块", "滑动验证", "完成验证", "请输入验证码")
CAPTCHA_BUTTONS = ("点击开始智能验证", "点击开始验证", "开始验证", "点击验证")
SECURITY_RETRY_SIGNS = ("需要安全校验，请重新提交", "需要安全验证，请重新提交",
                        "安全校验后重新提交", "安全验证后重新提交")
SECURITY_CONFIRM_BUTTONS = ("确认", "确定", "知道了")
CAPTCHA_DETECT = True

DETECT_JS = """() => {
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


async def detect_captcha(page):
    if not CAPTCHA_DETECT:
        return ""

    try:
        detail = await page.evaluate(DETECT_JS)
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


async def detect_security_retry(page):
    """识别问卷星提交后弹出的“需要安全校验，请重新提交”提示。"""
    if not CAPTCHA_DETECT:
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


async def click_security_confirm(page):
    selectors = ("button", "a", "[role=button]", "input[type=button]", "input[type=submit]",
                 ".layui-layer-btn0", ".weui-dialog__btn", ".wjxui-btn")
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


async def handle_security_retry(page, tag):
    global _captcha_hits
    hit = await detect_security_retry(page)
    if not hit:
        return False
    _captcha_hits += 1
    log(f"{tag} 🛑 问卷星要求安全校验后重新提交（{hit}）")
    clicked = await click_security_confirm(page)
    if clicked:
        log(f"{tag} ↳ 已关闭提示框")
    else:
        try:
            await page.bring_to_front()
        except Exception:
            pass
        notify_user("问卷星自动化", "未找到确认按钮，请切回浏览器手动点击『确认』")
        log(f"{tag} ⚠️ 没找到确认按钮，请手动点一下『确认』")

    loop = asyncio.get_running_loop()
    deadline = loop.time() + 15
    while loop.time() < deadline:
        await asyncio.sleep(0.5)
        if not await detect_security_retry(page):
            delay = random.uniform(*SECURITY_RETRY_DELAY)
            log(f"{tag} ⏳ 提示已关闭，等待 {delay:.1f} 秒后重新提交")
            await asyncio.sleep(delay)
            return True
    log(f"{tag} ⚠️ 安全校验提示仍未关闭，本份作废")
    return False


async def kick_captcha(page):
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


async def handle_captcha(page, tag, wait_seconds=None):
    global _captcha_hits
    wait_seconds = CAPTCHA_MANUAL_WAIT if wait_seconds is None else wait_seconds
    hit = await detect_captcha(page)
    if not hit:
        return False
    _captcha_hits += 1
    log(f"{tag} 🖐 命中问卷星安全验证（{hit}）")

    if CAPTCHA_AUTO_KICK:
        for _ in range(3):
            if await kick_captcha(page):
                log(f"{tag} ↳ 已自动点开验证，请把滑块拖过去")
                break
            await asyncio.sleep(0.8)

    try:
        await page.bring_to_front()
    except Exception:
        pass
    notify_user("问卷星自动化", "命中安全验证，请切回浏览器完成验证")

    if wait_seconds <= 0:
        log(f"{tag} ⚠️ 已配置为不等人工，本份作废")
        return False

    log(f"{tag} ⏳ 请在弹出的窗口里完成验证，最多等 {wait_seconds} 秒（过了自动继续）…")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds
    while loop.time() < deadline:
        await asyncio.sleep(1.2)
        if not await detect_captcha(page):
            log(f"{tag} ✓ 验证窗口已消失，继续提交")
            return True
    log(f"{tag} ⚠️ {wait_seconds} 秒内没等到验证通过，本份作废")
    return False


async def click_first_question(page, want):
    kw = ANSWER_TEXT[want]
    expect = ANSWER_VALUE[want]

    for attempt in range(1, 4):
        try:
            loc = page.locator("#div1 .ui-radio", has_text=kw).first
            if await loc.count():
                await loc.scroll_into_view_if_needed(timeout=2000)
                await loc.click(timeout=4000)
        except Exception as e:
            log(f"   ⚠️ 第 1 题点击异常（第 {attempt}/3 次）: {e}")

        await asyncio.sleep(random.uniform(0.25, 0.55))
        try:
            if await page.evaluate(Q1_CHECKED_JS) == expect:
                return True
        except Exception:
            pass

        try:
            await page.locator(f'#div1 .label[for="q1_{expect}"]').first.click(timeout=2500, force=True)
            await asyncio.sleep(0.3)
            if await page.evaluate(Q1_CHECKED_JS) == expect:
                return True
        except Exception:
            pass

    return False


def parse_answer_id(url):
    try:
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(url).query)
        return (q.get("joinactivity") or [""])[0]
    except Exception:
        return ""


async def check_page_outcome(page):
    """检查当前页面是否已提交成功或出现明确失败提示，返回 (status, detail)。"""
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if "completemobile" in url or "/join/complete" in url:
        return "success", parse_answer_id(page.url)

    try:
        info = await page.evaluate("""() => {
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
        }""")
    except Exception:
        info = {"errText": "", "bodyText": ""}

    body_text = info.get("bodyText") or ""
    err_text = info.get("errText") or ""
    if body_text and any(w in body_text for w in SUCCESS_WORDS):
        return "success", parse_answer_id(page.url)
    if err_text and any(w in err_text for w in FAIL_DIALOG_WORDS):
        return "fail", err_text[:80]
    if body_text and any(w in body_text for w in FAIL_PAGE_WORDS):
        return "fail", body_text[:80]
    return "pending", ""


async def submit_and_confirm(page, tag):
    loop = asyncio.get_running_loop()
    captcha_done = False
    security_retries = 0

    max_rounds = 2 + SECURITY_RETRY_LIMIT
    for _round in range(1, max_rounds + 1):
        if _round > 1:
            status, detail = await check_page_outcome(page)
            if status == "success":
                log(f"{tag} ✅ 提交成功（答卷号 {detail or '未解析'}）")
                return True, detail
            if status == "fail":
                log(f"{tag} ⚠️ 页面提示异常：{detail}")
                return False, ""

        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        if _round == 1:
            review_wait = random.uniform(*FINAL_REVIEW_SECONDS)
            log(f"{tag} 👀 提交前复核 {review_wait:.1f} 秒")
        else:
            review_wait = random.uniform(1.5, 3.0)
        await asyncio.sleep(review_wait)

        btn = page.locator("#ctlNext")
        if not await btn.count():
            status, detail = await check_page_outcome(page)
            if status == "success":
                log(f"{tag} ✅ 提交成功（答卷号 {detail or '未解析'}）")
                return True, detail
            if status == "fail":
                log(f"{tag} ⚠️ 页面提示异常：{detail}")
                return False, ""
            log(f"{tag} ⚠️ 找不到提交按钮 #ctlNext，本份作废")
            return False, ""
        try:
            await btn.first.click(force=True, timeout=8000)
        except Exception as e:
            log(f"{tag} ⚠️ 点提交出错：{e}")
            return False, ""

        deadline = loop.time() + 45
        while loop.time() < deadline:
            status, detail = await check_page_outcome(page)
            if status == "success":
                log(f"{tag} ✅ 提交成功（答卷号 {detail or '未解析'}）")
                return True, detail
            if status == "fail":
                log(f"{tag} ⚠️ 页面提示异常：{detail}")
                return False, ""

            if await detect_security_retry(page):
                security_retries += 1
                if security_retries > SECURITY_RETRY_LIMIT:
                    log(f"{tag} ⚠️ 连续 {security_retries} 次要求重新安全校验，停止重复提交")
                    return False, ""
                if not await handle_security_retry(page, tag):
                    return False, ""
                break

            if await detect_captcha(page):
                if captcha_done:
                    log(f"{tag} ⚠️ 验证刚过又弹一次，本份作废")
                    return False, ""
                captcha_done = True
                if not await handle_captcha(page, tag):
                    return False, ""
                await asyncio.sleep(random.uniform(2.0, 4.0))
                break

            await asyncio.sleep(0.5)
        else:
            log(f"{tag} ⚠️ 提交后 45 秒没等到成功页")
            return False, ""

    log(f"{tag} ⚠️ 验证/重提交轮次用尽，本份作废")
    return False, ""


async def submit_one(browser, want, tag):
    global _captcha_hits
    _captcha_hits = 0

    ctx_kwargs = {
        "viewport": {"width": 1280 + random.choice([0, 4, 8]), "height": VIEWPORT_HEIGHT},
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
    }
    if UA:
        ctx_kwargs["user_agent"] = UA
    if PROXY_SERVER:
        ctx_kwargs["proxy"] = {"server": PROXY_SERVER}
    context = await browser.new_context(**ctx_kwargs)
    page = await context.new_page()
    try:
        await page.add_init_script(INIT_SCRIPT)
    except Exception:
        pass
    try:
        await page.goto(SURVEY_URL, timeout=45000, wait_until="domcontentloaded")
        await page.wait_for_selector("#div1", timeout=20000)
        initial_read = random.uniform(*INITIAL_READ_SECONDS)
        log(f"{tag} 👀 浏览问卷说明 {initial_read:.1f} 秒")
        await page.wait_for_timeout(round(initial_read * 1000))

        if await detect_captcha(page):
            if not await handle_captcha(page, tag):
                return False, ""

        if not await click_first_question(page, want):
            log(f"{tag} ⚠️ 第 1 题没能选中「{ANSWER_TEXT[want]}」，本份作废")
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
                log(f"{tag} ⚠️ 选「否」后没跳转到结束页，本份作废")
                return False, ""
            await asyncio.sleep(random.uniform(1.5, 3.5))
            log(f"{tag} 第 1 题＝否，已跳转到结束，准备提交")
        else:

            picked_feedback = peek_feedback_texts(10)
            fill_payload = {"feedback": picked_feedback, "timing": HUMAN_TIMING_MS}
            stat = await page.evaluate(FILL_ALL_JS, fill_payload)
            used_texts += int(stat.get("texts", 0))
            bad = await page.evaluate(BAD_TOPICS_JS)
            if bad:
                await asyncio.sleep(0.3)
                remaining_feedback = picked_feedback[used_texts:] or picked_feedback
                stat2 = await page.evaluate(FILL_ALL_JS, {"feedback": remaining_feedback, "timing": HUMAN_TIMING_MS})
                used_texts += int(stat2.get("texts", 0))
                log(f"{tag} 补填一轮：{stat2}")
                bad = await page.evaluate(BAD_TOPICS_JS)
            if bad:
                log(f"{tag} ⚠️ 仍有必填题未答（题号 {bad}），本份作废")
                return False, ""
            log(f"{tag} 第 1 题＝是，逐题作答完成（{stat['elapsedMs'] / 1000:.1f} 秒）：{stat}")

        if await detect_captcha(page):
            if not await handle_captcha(page, tag):
                return False, ""

        ok, rid = await submit_and_confirm(page, tag)
        if ok and used_texts > 0:
            consume_feedback_texts(used_texts)
        return ok, rid

    except Exception as e:
        log(f"{tag} ⚠️ 本份出错: {e}")
        return False, ""
    finally:
        try:
            await context.close()
        except Exception:
            pass


def load_state(path, url, expected_quota=None, allow_restart_if_done=False):
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                st = json.load(f)
            if st.get("url") != url or not isinstance(st.get("done"), dict):
                log("进度文件与当前问卷不一致，按新任务重新计数")
                return None
            if expected_quota is not None:
                if st.get("quota") != expected_quota:
                    log("进度文件配额与当前任务不一致，按新任务重新计数")
                    return None
                if allow_restart_if_done and all(
                    int(st["done"].get(k, 0)) >= expected_quota[k] for k in expected_quota
                ):
                    log("上次同配额任务已完成，本次按新任务重新计数")
                    return None
            return st
    except Exception as e:
        log(f"读取进度文件失败，重新计数: {e}")
    return None


def save_state(path, state):
    state["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    temp_path = path + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
    except Exception as e:
        log(f"写进度文件失败: {e}")


def build_quota(args):
    if args.test:
        return dict(TEST_PLAN), dict(TEST_PLAN), STATE_TEST_FILE, GAP_TEST, "测试"
    if args.yes is not None or args.no is not None:
        plan = {"yes": max(0, int(args.yes or 0)), "no": max(0, int(args.no or 0))}
        return plan, plan, STATE_CUSTOM_FILE, GAP_PRODUCTION, "自定义"
    total = {"yes": TARGET_YES, "no": TARGET_NO}
    quota = {k: max(0, total[k] - int(ALREADY_SUBMITTED.get(k, 0))) for k in total}
    return quota, total, STATE_FILE, GAP_PRODUCTION, "正式"


async def main():
    global CAPTCHA_MANUAL_WAIT, PROXY_SERVER, CAPTCHA_DETECT, VIEWPORT_HEIGHT

    ap = argparse.ArgumentParser(description="问卷星自动化 V2.5（macOS/Windows 通用版 + 第 1 题配额 + 安全验证处理）")
    ap.add_argument("--test", action="store_true", help="测试跑：是 1 份 / 否 1 份，用独立进度文件")
    ap.add_argument("--yes", type=int, default=None, help="本次只跑「是」多少份")
    ap.add_argument("--no", type=int, default=None, help="本次只跑「否」多少份")
    ap.add_argument("--slow", action="store_true", help="慢速模式：每份间隔 20~35 秒，降低安全校验触发率")
    ap.add_argument("--wait-captcha", type=int, default=None, help="人工过验证的等待秒数，0 = 不等")
    ap.add_argument("--plan", action="store_true", help="只打印配额计划，不启动浏览器")
    ap.add_argument("--reset", action="store_true", help="清空进度后重新开始")
    ap.add_argument("--no-captcha", action="store_true", help="完全不检测验证码，闷头填")
    ap.add_argument("--proxy", default=None, help="每个浏览器上下文走代理，如 http://127.0.0.1:7897（换 IP 用）")
    ap.add_argument("--batch", type=int, default=0, help="每跑 N 份整体休息一次，0 = 不休息")
    ap.add_argument("--rest", type=int, default=600, help="每批之间的休息秒数，默认 600")
    ap.add_argument("--browser", choices=("auto", "chrome", "msedge", "chromium"), default="auto",
                    help="指定浏览器，默认 auto（macOS 优先 Chrome，Windows 优先 Edge，找不到自动回退）")
    ap.add_argument("--height", type=int, default=None, help="浏览器视口高度，默认 macOS=760 / Windows=900")
    args = ap.parse_args()

    quota, total, state_path, gap, mode = build_quota(args)
    if args.slow:
        gap = GAP_SLOW
    if args.wait_captcha is not None:
        CAPTCHA_MANUAL_WAIT = max(0, int(args.wait_captcha))
    if args.height is not None:
        VIEWPORT_HEIGHT = max(600, int(args.height))
    if args.proxy is not None:
        PROXY_SERVER = args.proxy.strip()
    if args.no_captcha:
        CAPTCHA_DETECT = False

    batch_size = max(0, int(args.batch or 0))
    rest_seconds = max(0, int(args.rest or 0))

    log("=" * 60)
    log(f"任务模式：{mode}｜问卷：{SURVEY_URL}")
    log(f"第 1 题总目标：「是」{total['yes']} 份 /「否」{total['no']} 份（合计 {sum(total.values())} 份）")
    if mode == "正式" and (ALREADY_SUBMITTED.get("yes") or ALREADY_SUBMITTED.get("no")):
        log(f"历史已提交：是 {ALREADY_SUBMITTED.get('yes', 0)} / 否 {ALREADY_SUBMITTED.get('no', 0)}"
            f" → 本次还需：是 {quota['yes']} / 否 {quota['no']}")
    log(f"本次要跑：是 {quota['yes']} 份 / 否 {quota['no']} 份（提交成功才计一份）")
    log(f"份间间隔 {gap[0]:.1f}~{gap[1]:.1f} 秒｜验证码人工等待 {CAPTCHA_MANUAL_WAIT} 秒"
        f"｜连续 {CAPTCHA_GIVE_UP} 次验证码触发冷却")
    log("作答节奏：逐题阅读 0.65~1.8 秒｜点击间隔 0.22~0.65 秒｜简答逐字输入｜随机停顿")
    log(f"运行环境：{'macOS' if IS_MACOS else sys.platform}｜浏览器：{args.browser}｜视口高度：{VIEWPORT_HEIGHT}")
    log(f"验证码检测：{'关闭（--no-captcha）' if not CAPTCHA_DETECT else '开启（只认真实弹窗，普通问卷页不会误判）'}")
    if PROXY_SERVER:
        log(f"代理：{PROXY_SERVER}（每份新建上下文都走它）")
    if batch_size > 0:
        log(f"分批：每 {batch_size} 份休息 {rest_seconds} 秒")
    log("=" * 60)

    if args.plan:
        return 0
    if not SURVEY_URL.startswith(("http://", "https://")):
        log("❌ SURVEY_URL 尚未填写有效的问卷链接（需以 http:// 或 https:// 开头），请先修改脚本顶部配置。")
        return 1
    if args.reset and os.path.isfile(state_path):
        os.remove(state_path)
        log(f"已清空进度文件 {os.path.basename(state_path)}")
    if sum(quota.values()) == 0:
        log("配额已经跑满，无需再跑。要重跑请加 --reset 或改 ALREADY_SUBMITTED。")
        return 0

    if not get_feedback_pool():
        log("⚠️ 简答题答案池为空，请先在 FEEDBACK_POOL 里写文案，或创建 简答题答案池.txt")
        return 1

    is_ephemeral_mode = mode in ("测试", "自定义")
    state = None if args.reset else load_state(
        state_path,
        SURVEY_URL,
        expected_quota=quota if is_ephemeral_mode else None,
        allow_restart_if_done=is_ephemeral_mode,
    )
    if state:
        done = {k: min(int(state.get("done", {}).get(k, 0)), quota[k]) for k in quota}
        log(f"发现进度文件，继续跑：已完成 是 {done['yes']} / 否 {done['no']}")
    else:
        done = {k: 0 for k in quota}
    state = {
        "url": SURVEY_URL,
        "quota": dict(quota),
        "done": dict(done),
        "attempts": int((state or {}).get("attempts", 0)),
        "started": (state or {}).get("started") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "records": list((state or {}).get("records", [])),
    }

    remaining = {k: quota[k] - done[k] for k in quota}
    attempt_cap = max(10, sum(remaining.values()) * MAX_ATTEMPT_FACTOR)
    t_start = time.time()
    submissions_this_run = 0
    attempts_this_run = 0
    captcha_streak = 0

    async with async_playwright() as p:
        browser = await launch_browser(p, args.browser)
        try:
            while sum(remaining.values()) > 0:
                if attempts_this_run >= attempt_cap:
                    log(f"❌ 本次尝试次数达到上限 {attempt_cap}，停止。剩余配额：{remaining}")
                    break

                answer = pick_next_answer(remaining, quota)
                ok, rid = False, ""
                for i in range(1, MAX_RETRY_PER_SURVEY + 1):
                    attempts_this_run += 1
                    state["attempts"] += 1
                    finished = sum(done.values())
                    tag = (f"[{finished}/{sum(quota.values())}｜第 {state['attempts']} 次尝试"
                           f"｜重试 {i}/{MAX_RETRY_PER_SURVEY}｜目标={answer}]")
                    ok, rid = await submit_one(browser, answer, tag)
                    if ok:
                        break
                    if i < MAX_RETRY_PER_SURVEY:
                        log(f"   ↻ 本份未成功，不占配额，重试同一种选择「{answer}」")
                        retry_wait = random.uniform(25.0, 45.0) if _captcha_hits else random.uniform(5.0, 8.0)
                        log(f"   ↳ 重试前等待 {retry_wait:.1f} 秒")
                        await asyncio.sleep(retry_wait)

                if not ok:
                    log(f"❌ 「{answer}」连续 {MAX_RETRY_PER_SURVEY} 次未成功：可能是选项文字变了、"
                        f"被频控或验证码一直没过。已停止，进度已保存。")
                    log(f"   当前剩余配额：{remaining}")
                    log(f"   处理建议：① 暂停一段时间后只开一个脚本；"
                        f"② 加 --slow 降速；③ 加 --wait-captcha 300 留更久的手动验证时间。")
                    save_state(state_path, state)
                    break

                done[answer] += 1
                remaining[answer] -= 1
                submissions_this_run += 1
                state["done"] = dict(done)
                state["records"].append({
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "answer": answer,
                    "answer_id": rid,
                    "captcha": _captcha_hits,
                })
                save_state(state_path, state)

                used = time.time() - t_start
                avg = used / max(1, submissions_this_run)
                eta = avg * sum(remaining.values())
                log(f"📊 进度：是 {done['yes']}/{quota['yes']}｜否 {done['no']}/{quota['no']}"
                    f"｜已耗时 {used / 60:.1f} 分钟｜预计剩余 {eta / 60:.1f} 分钟")

                if _captcha_hits:
                    captcha_streak += 1
                    if captcha_streak >= CAPTCHA_GIVE_UP:
                        log(f"⛔ 连续 {captcha_streak} 份都撞验证码，判定已被问卷星按 IP 频控。")
                        log(f"   冷却 {COOLDOWN_SECONDS} 秒；期间不要重复启动脚本，"
                            f"后续可改用 --slow 慢速模式。")
                        await asyncio.sleep(COOLDOWN_SECONDS)
                        captcha_streak = 0
                else:
                    captcha_streak = 0

                if sum(remaining.values()) > 0:
                    if batch_size > 0 and submissions_this_run % batch_size == 0:
                        log(f"☕ 已跑 {submissions_this_run} 份，按 --batch 休息 {rest_seconds} 秒降频…")
                        await asyncio.sleep(rest_seconds)
                    else:
                        wait = random.uniform(*gap)
                        if captcha_streak:
                            wait = max(wait, BACKOFF_MIN_GAP * (2 ** (captcha_streak - 1)))
                        wait = min(wait, 60.0)
                        await asyncio.sleep(wait)
        finally:
            try:
                await browser.close()
            except Exception:
                pass

    save_state(state_path, state)
    done_sum = sum(done.values())
    log("=" * 60)
    log(f"🎉 任务结束：本次成功 {submissions_this_run} 份，累计 {done_sum} 份"
        f"（目标：是 {quota['yes']} / 否 {quota['no']}）")
    log(f"第 1 题实际分布：是 {done['yes']} 份 / 否 {done['no']} 份")
    if done == quota:
        log("✅ 配额已精确达成。")
    else:
        log(f"⚠️ 未打满，剩余配额：{remaining}")
        log("   直接重新运行本脚本会自动续跑补齐；要重新计数加 --reset。")
    return 0

if __name__ == "__main__":
    if not acquire_instance_lock():
        log("❌ 已有一个问卷脚本正在运行，本次拒绝启动。请勿重复双击。")
        sys.exit(2)
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        log("已手动中断（Ctrl+C），进度已保存，下次运行自动续跑。")
        sys.exit(130)
    finally:
        release_instance_lock()
