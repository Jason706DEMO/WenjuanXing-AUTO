# -*- coding: utf-8 -*-
"""
问卷星自动化 V2.7（Edge 版）· 固定份数 + 第 1 题定向配额

本版改动（相对原版）：
  1. 第 1 题（筛选题）按配额精确投放：选「是（请继续作答）」= 230 份，选「否（感谢您的参与，问卷到此结束）」= 50 份；
  2. 只有「提交被问卷星确认成功」才扣一份配额，失败/验证码/页面异常自动重试，不吃配额；
  3. 「否」分支靠真实点击触发问卷星的逻辑跳转（其余题目会被隐藏），再点提交，同样计入配额；
  4. 进度写入 运行进度.json，跑一半断了再启动会自动续跑，不会多跑也不会少跑；
  5. 每份的答案依旧随机，简答题从答案池抽。

用法：
    python wenjuanxing_auto_v2_7_fixed_quota_edge.py                 # 正式跑：是 230 份 / 否 50 份
    python wenjuanxing_auto_v2_7_fixed_quota_edge.py --test          # 测试跑：是 1 份 / 否 1 份（不占正式进度）
    python wenjuanxing_auto_v2_7_fixed_quota_edge.py --yes 3 --no 2  # 本次只跑指定份数
    python wenjuanxing_auto_v2_7_fixed_quota_edge.py --plan          # 只打印配额计划，不启动浏览器
    python wenjuanxing_auto_v2_7_fixed_quota_edge.py --reset         # 清空正式进度后重跑
"""
import argparse
import asyncio
import json
import os
import random
import sys
import time
from datetime import datetime

from playwright.async_api import async_playwright

# ==================== 配置区域 ====================
SURVEY_URL = "https://v.wjx.cn/vm/wY9wtv0.aspx#"  # 你的问卷链接

# ---------- 第 1 题固定份数 ----------
TARGET_YES = 230   # 选「是（请继续作答）」
TARGET_NO = 50     # 选「否（感谢您的参与，问卷到此结束）」

# 之前已经提交进问卷后台的份数（手工填的 / 早期测试填的），会从上面两个目标里扣掉，
# 这样问卷后台的最终总数精确等于 TARGET_YES : TARGET_NO。
# 后台已经清空、想从 0 开始算，就把两个数字都改成 0。
# 当前已含：结构联调 1 是 / 1 否、--test 自测 1 是 / 1 否、试跑中断前 4 是 / 1 否 = 6 是 / 3 否
# 于是本次只需再补 224 是 / 47 否，问卷后台总数正好落在 230 : 50。
# 后台若已清空（或你在后台删掉了历史答卷），把这两个数字改成 0 即可从零算起。
ALREADY_SUBMITTED = {"yes": 6, "no": 3}

# 测试模式份数（--test 用，走独立进度文件，不影响正式配额）
TEST_PLAN = {"yes": 1, "no": 1}

# 第 1 题选项文字 -> 对应的 radio value（问卷星 div1 里的 q1_1 / q1_2）
ANSWER_TEXT = {"yes": "请继续作答", "no": "感谢您的参与"}
ANSWER_VALUE = {"yes": "1", "no": "2"}

# 同一份最多重试几次（点错/提交失败都不占配额）
MAX_RETRY_PER_SURVEY = 3
# 全局尝试上限 = 待跑份数 × 该倍数，防止选项文字不匹配时死循环
MAX_ATTEMPT_FACTOR = 6
# 提交后撞上滑块/验证码时给多少秒人工处理（0 = 不等，直接算失败重试）
CAPTCHA_MANUAL_WAIT = 30

# 每份之间的随机停顿（秒）：正式跑稍微拉开，测试跑快一点
GAP_PRODUCTION = (3.0, 6.0)
GAP_TEST = (0.8, 1.5)

# ---------- 简答题：随机填写内容 ----------
# 两种准备方式，任选其一：
#   1) 直接把文案写进下面的 FEEDBACK_POOL，一行一条；
#   2) 或者同目录放一个 txt（默认名：简答题答案池.txt），一行一条，脚本会优先读它。
# 空行和以 # 开头的行会被忽略。
HERE = os.path.dirname(os.path.abspath(__file__))
FEEDBACK_FILE = os.path.join(HERE, "简答题答案池.txt")
STATE_FILE = os.path.join(HERE, "运行进度.json")
STATE_TEST_FILE = os.path.join(HERE, "运行进度_测试.json")
LOG_FILE = os.path.join(HERE, "运行日志.txt")

# 下面是备用副本（与 简答题答案池.txt 内容一致），txt 缺失时才会用到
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
    # >>> 在这里继续添加你的文案，一行一条 <<<
]

# True ：多份问卷之间尽量不重复，答案池抽完一轮后才重新洗牌
# False：每次都从答案池里纯随机抽，允许重复
FEEDBACK_NO_REPEAT = True
# =================================================

_pool_cache = None      # 答案池缓存
_feedback_bag = []      # 去重模式下的待抽队列


# ------------------------------------------------------------------ 日志
def log(msg):
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ------------------------------------------------------------------ 答案池
def get_feedback_pool():
    """加载答案池：优先 FEEDBACK_FILE 指向的 txt，其次内置 FEEDBACK_POOL。"""
    global _pool_cache
    if _pool_cache is not None:
        return _pool_cache

    pool = []
    try:
        if FEEDBACK_FILE and os.path.isfile(FEEDBACK_FILE):
            with open(FEEDBACK_FILE, "r", encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        pool.append(line)
            if pool:
                log(f"已从 {os.path.basename(FEEDBACK_FILE)} 读取 {len(pool)} 条简答题答案")
    except Exception as e:
        log(f"读取答案文件失败，改用内置答案池: {e}")

    if not pool:
        pool = [t.strip() for t in FEEDBACK_POOL if t and t.strip()]
        if pool:
            log(f"已使用内置答案池，共 {len(pool)} 条简答题答案")

    _pool_cache = pool
    return _pool_cache


def pick_feedback_text():
    """随机取一条简答题答案。"""
    global _feedback_bag
    pool = get_feedback_pool()
    if not pool:
        return "FEEDBACK_TEXT_PLACEHOLDER"

    if not FEEDBACK_NO_REPEAT or len(pool) == 1:
        return random.choice(pool)

    if not _feedback_bag:
        _feedback_bag = list(pool)
        random.shuffle(_feedback_bag)
    return _feedback_bag.pop()


# ------------------------------------------------------------------ 配额调度
def pick_next_answer(remaining, plan):
    """按剩余配额挑这一份该选「是」还是「否」。

    谁的「剩余占比」落后于「目标占比」就补谁，230:50 会均匀铺满整条时间线；
    剩余配额清零时，总数一定精确等于 plan。
    """
    live = {k: v for k, v in remaining.items() if v > 0}
    if not live:
        return None
    left = sum(live.values())
    total = sum(plan.values()) or 1
    return max(live, key=lambda k: live[k] / left - plan[k] / total)


# ------------------------------------------------------------------ 页面动作
Q1_CHECKED_JS = """() => {
  const r = document.querySelector('#div1 input[type=radio]:checked');
  return r ? r.value : '';
}"""

VISIBLE_FIELDS_JS = """() => [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null).length"""

# 一条 JS 把整页题目填完（点的是 a.jqradio / a.jqcheck / a.rate-offlarge，
# 问卷星的事件绑在这些 a 上，点隐藏的 input 会被 jQuery 回滚）
FILL_ALL_JS = r"""(fb) => {
  const stat = {rates: 0, checks: 0, radios: 0, texts: 0, otherSkipped: 0};
  const blocks = [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null);

  for (const b of blocks) {
    if (b.getAttribute('topic') === '1') continue;          // 第 1 题由配额逻辑处理

    // A. 5 点量表题（第 6~26 题）
    const rates = [...b.querySelectorAll('a.rate-offlarge')].filter(n => n.offsetParent !== null);
    if (rates.length) {
      if (!rates.some(n => /rate-on/.test(n.className || ''))) {
        rates[Math.floor(Math.random() * rates.length)].click();
        stat.rates++;
      }
      continue;
    }

    // B. 多选题（第 3、28 题；「其他（请注明）」这类带输入框的选项先绕开）
    const boxes = [...b.querySelectorAll('.ui-checkbox')].filter(n => n.offsetParent !== null);
    if (boxes.length) {
      const usable = boxes.filter(x => {
        const inp = x.querySelector('input[type=checkbox]');
        return inp && !inp.getAttribute('rel') && !x.querySelector('input.OtherText');
      });
      stat.otherSkipped += boxes.length - usable.length;
      if (!boxes.some(x => { const i = x.querySelector('input[type=checkbox]'); return i && i.checked; })) {
        const pool = usable.length ? usable : boxes;
        const n = Math.min(pool.length, 1 + Math.floor(Math.random() * 3));
        const idx = [...pool.keys()].sort(() => Math.random() - 0.5).slice(0, n);
        for (const i of idx) {
          const a = pool[i].querySelector('a.jqcheck');
          if (a) { a.click(); stat.checks++; }
        }
      }
      continue;
    }

    // C. 填空题（第 29 题等）
    const ts = [...b.querySelectorAll('textarea, input[type=text]')]
      .filter(n => n.offsetParent !== null && !n.classList.contains('OtherText'));
    if (ts.length) {
      const t = ts[0];
      if (!t.value) {
        t.value = fb[Math.floor(Math.random() * fb.length)];
        t.dispatchEvent(new Event('input', {bubbles: true}));
        t.dispatchEvent(new Event('change', {bubbles: true}));
        t.dispatchEvent(new Event('blur', {bubbles: true}));
        stat.texts++;
      }
      continue;
    }

    // D. 单选题
    const rs = [...b.querySelectorAll('a.jqradio')].filter(n => n.offsetParent !== null);
    if (rs.length && !b.querySelector('input[type=radio]:checked')) {
      rs[Math.floor(Math.random() * rs.length)].click();
      stat.radios++;
    }
  }
  return stat;
}"""

# 提交前自检：还有哪些必填题没答
BAD_TOPICS_JS = """() => {
  const blocks = [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null);
  const bad = [];
  for (const b of blocks) {
    if (b.getAttribute('req') !== '1') continue;
    const ok = b.querySelector('input[type=radio]:checked, input[type=checkbox]:checked') ||
               b.querySelector('a.rate-onlarge, a.rate-on') ||
               (() => { const t = b.querySelector('textarea, input[type=text]'); return t && t.value; })();
    if (!ok) bad.push(b.getAttribute('topic'));
  }
  return bad;
}"""

SUCCESS_WORDS = ("您的答卷已经提交", "提交成功", "问卷已提交", "答卷已提交")
CAPTCHA_WORDS = ("请完成验证", "安全验证", "拖动滑块", "请拖动", "图形验证", "滑动验证", "验证码")
FAIL_WORDS = ("请选择选项", "为必填", "不能为空", "请填写", "已经提交过", "已经填写过",
              "提交失败", "网络异常", "问卷已停止", "已达到上限", "不能重复填写")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0")


async def click_first_question(page, want):
    """真实鼠标点击第 1 题：是（请继续作答）/ 否（感谢您的参与…），并用 input:checked 回读确认。"""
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

        # 兜底：直接点 label（for=q1_1 / q1_2）
        try:
            await page.locator(f'#div1 .label[for="q1_{expect}"]').first.click(timeout=2500, force=True)
            await asyncio.sleep(0.3)
            if await page.evaluate(Q1_CHECKED_JS) == expect:
                return True
        except Exception:
            pass

    return False


async def wait_submit_result(page, timeout=30.0, captcha_wait=0, loop=None):
    """判断提交结果：success / captcha / fail / timeout。"""
    loop = loop or asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            url = (page.url or "").lower()
        except Exception:
            url = ""
        if "completemobile" in url or "complete" in url:
            return "success"

        try:
            text = await page.evaluate("() => (document.body.innerText || '').replace(/\\s+/g, ' ')")
        except Exception:
            text = ""

        if any(w in text for w in SUCCESS_WORDS):
            return "success"
        if any(w in text for w in CAPTCHA_WORDS):
            if captcha_wait > 0:
                log(f"   🖐 出现验证码/滑块，请在 {captcha_wait} 秒内手动完成…")
                cd = loop.time() + captcha_wait
                while loop.time() < cd:
                    await asyncio.sleep(1.5)
                    try:
                        t2 = await page.evaluate("() => (document.body.innerText || '')")
                    except Exception:
                        t2 = ""
                    if any(w in t2 for w in SUCCESS_WORDS):
                        return "success"
                    if not any(w in t2 for w in CAPTCHA_WORDS):
                        break
            return "captcha"
        if any(w in text for w in FAIL_WORDS):
            return "fail"
        await asyncio.sleep(0.5)
    return "timeout"


def parse_answer_id(url):
    """从提交成功页 URL 里抠出 joinactivity（答卷编号），失败就返回空串。"""
    try:
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(url).query)
        return (q.get("joinactivity") or [""])[0]
    except Exception:
        return ""


async def submit_one(browser, want, tag):
    """填一份问卷。只有第 1 题选对 + 提交被确认成功，才返回 (True, 答卷号)。"""
    context = await browser.new_context(user_agent=UA, viewport={"width": 1280, "height": 900})
    page = await context.new_page()
    try:
        await page.goto(SURVEY_URL, timeout=45000, wait_until="domcontentloaded")
        await page.wait_for_selector("#div1", timeout=20000)
        await page.wait_for_timeout(random.randint(500, 1100))

        # 1) 第 1 题：按配额选是/否
        if not await click_first_question(page, want):
            log(f"{tag} ⚠️ 第 1 题没能选中「{ANSWER_TEXT[want]}」，本份作废")
            return False, ""

        if want == "no":
            # 2) 「否」：问卷星逻辑跳转会把其余题目全部隐藏，只剩第 1 题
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
            log(f"{tag} 第 1 题＝否，已跳转到结束，准备提交")
        else:
            # 2) 「是」：把这一页所有题目填满，并做必填自检
            stat = await page.evaluate(FILL_ALL_JS, get_feedback_pool())
            bad = await page.evaluate(BAD_TOPICS_JS)
            if bad:
                await asyncio.sleep(0.3)
                stat2 = await page.evaluate(FILL_ALL_JS, get_feedback_pool())
                log(f"{tag} 补填一轮：{stat2}")
                bad = await page.evaluate(BAD_TOPICS_JS)
            if bad:
                log(f"{tag} ⚠️ 仍有必填题未答（题号 {bad}），本份作废")
                return False, ""
            log(f"{tag} 第 1 题＝是，整页已填：{stat}")

        # 3) 提交
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await asyncio.sleep(random.uniform(0.3, 0.7))
        btn = page.locator("#ctlNext")
        if not await btn.count():
            log(f"{tag} ⚠️ 找不到提交按钮 #ctlNext，本份作废")
            return False, ""
        await btn.first.click(force=True, timeout=8000)

        status = await wait_submit_result(page, timeout=30, captcha_wait=CAPTCHA_MANUAL_WAIT)
        if status == "success":
            rid = parse_answer_id(page.url)
            log(f"{tag} ✅ 提交成功（答卷号 {rid or '未解析'}）")
            return True, rid
        if status == "captcha":
            log(f"{tag} ⚠️ 被验证码/滑块拦下，本份不计入配额")
        elif status == "fail":
            log(f"{tag} ⚠️ 页面提示填写异常，本份不计入配额")
        else:
            log(f"{tag} ⚠️ 提交结果未确认（超时），本份不计入配额")
        return False, ""

    except Exception as e:
        log(f"{tag} ⚠️ 本份出错: {e}")
        return False, ""
    finally:
        try:
            await context.close()
        except Exception:
            pass


# ------------------------------------------------------------------ 进度存档
def load_state(path, url):
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                st = json.load(f)
            if st.get("url") == url and isinstance(st.get("done"), dict):
                return st
            log("进度文件与当前问卷不一致，按新任务重新计数")
    except Exception as e:
        log(f"读取进度文件失败，重新计数: {e}")
    return None


def save_state(path, state):
    state["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"写进度文件失败: {e}")


# ------------------------------------------------------------------ 主流程
def build_quota(args):
    """算出本次要跑的份数、总目标、进度文件路径、份间停顿。"""
    if args.test:
        return dict(TEST_PLAN), dict(TEST_PLAN), STATE_TEST_FILE, GAP_TEST, "测试"
    if args.yes is not None or args.no is not None:
        plan = {"yes": int(args.yes or 0), "no": int(args.no or 0)}
        return plan, plan, STATE_FILE, GAP_PRODUCTION, "自定义"
    total = {"yes": TARGET_YES, "no": TARGET_NO}
    quota = {k: max(0, total[k] - int(ALREADY_SUBMITTED.get(k, 0))) for k in total}
    return quota, total, STATE_FILE, GAP_PRODUCTION, "正式"


async def main():
    ap = argparse.ArgumentParser(description="问卷星自动化 V2.7（固定份数 + 第 1 题配额）")
    ap.add_argument("--test", action="store_true", help="测试跑：是 1 份 / 否 1 份，用独立进度文件")
    ap.add_argument("--yes", type=int, default=None, help="本次只跑「是」多少份")
    ap.add_argument("--no", type=int, default=None, help="本次只跑「否」多少份")
    ap.add_argument("--plan", action="store_true", help="只打印配额计划，不启动浏览器")
    ap.add_argument("--reset", action="store_true", help="清空进度后重新开始")
    args = ap.parse_args()

    quota, total, state_path, gap, mode = build_quota(args)

    if args.reset and os.path.isfile(state_path):
        os.remove(state_path)
        log(f"已清空进度文件 {os.path.basename(state_path)}")

    log("=" * 60)
    log(f"任务模式：{mode}｜问卷：{SURVEY_URL}")
    log(f"第 1 题总目标：「是」{total['yes']} 份 /「否」{total['no']} 份（合计 {sum(total.values())} 份）")
    if mode == "正式" and (ALREADY_SUBMITTED.get("yes") or ALREADY_SUBMITTED.get("no")):
        log(f"历史已提交：是 {ALREADY_SUBMITTED.get('yes', 0)} / 否 {ALREADY_SUBMITTED.get('no', 0)}"
            f" → 本次还需：是 {quota['yes']} / 否 {quota['no']}")
    log(f"本次要跑：是 {quota['yes']} 份 / 否 {quota['no']} 份（提交成功才计一份）")
    log("=" * 60)

    if args.plan:
        return 0
    if sum(quota.values()) == 0:
        log("配额已经跑满，无需再跑。要重跑请加 --reset 或改 ALREADY_SUBMITTED。")
        return 0

    if not get_feedback_pool():
        log("⚠️ 简答题答案池为空，请先在 FEEDBACK_POOL 里写文案，或创建 简答题答案池.txt")
        return 1

    # 续跑
    state = None if args.reset else load_state(state_path, SURVEY_URL)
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

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, channel="msedge")
        try:
            while sum(remaining.values()) > 0:
                if state["attempts"] >= attempt_cap:
                    log(f"❌ 尝试次数达到上限 {attempt_cap}，停止。剩余配额：{remaining}")
                    break

                answer = pick_next_answer(remaining, quota)
                ok, rid = False, ""
                for i in range(1, MAX_RETRY_PER_SURVEY + 1):
                    state["attempts"] += 1
                    finished = sum(done.values())
                    tag = (f"[{finished}/{sum(quota.values())}｜第 {state['attempts']} 次尝试"
                           f"｜重试 {i}/{MAX_RETRY_PER_SURVEY}｜目标={answer}]")
                    ok, rid = await submit_one(browser, answer, tag)
                    if ok:
                        break
                    if i < MAX_RETRY_PER_SURVEY:
                        log(f"   ↻ 本份未成功，不占配额，重试同一种选择「{answer}」")
                        await asyncio.sleep(random.uniform(2.0, 4.0))

                if not ok:
                    log(f"❌ 「{answer}」连续 {MAX_RETRY_PER_SURVEY} 次未成功：可能是选项文字变了、"
                        f"被频控或需要验证码。已停止，进度已保存。")
                    log(f"   当前剩余配额：{remaining}")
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
                })
                save_state(state_path, state)

                used = time.time() - t_start
                avg = used / max(1, submissions_this_run)
                eta = avg * sum(remaining.values())
                log(f"📊 进度：是 {done['yes']}/{quota['yes']}｜否 {done['no']}/{quota['no']}"
                    f"｜已耗时 {used / 60:.1f} 分钟｜预计剩余 {eta / 60:.1f} 分钟")

                if sum(remaining.values()) > 0:
                    await asyncio.sleep(random.uniform(*gap))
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
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        log("已手动中断（Ctrl+C），进度已保存，下次运行自动续跑。")
        sys.exit(130)
