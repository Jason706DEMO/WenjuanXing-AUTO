import asyncio
import os
import random
from playwright.async_api import async_playwright

# ==================== 配置区域 ====================
SURVEY_URL = "https://v.wjx.cn/vm/hclLMJ5.aspx"  # 你的新问卷链接
TARGET_COUNT = 1  # 期望成功刷入的份数（测试时先设为 1）

# ---------- 简答题：随机填写内容 ----------
# 两种准备方式，任选其一：
#   1) 直接把文案写进下面的 FEEDBACK_POOL，一行一条；
#   2) 或者同目录放一个 txt（默认名：简答题答案池.txt），一行一条，脚本会优先读它。
# 空行和以 # 开头的行会被忽略。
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

# 答案文件路径（存在则优先使用；不想用文件就删掉这一行或改成 None）
FEEDBACK_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "简答题答案池.txt"
)

# True ：多份问卷之间尽量不重复，答案池抽完一轮后才重新洗牌
# False：每次都从答案池里纯随机抽，允许重复
FEEDBACK_NO_REPEAT = True
# =================================================

_pool_cache = None      # 答案池缓存
_feedback_bag = []      # 去重模式下的待抽队列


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
                print(f"已从 {os.path.basename(FEEDBACK_FILE)} 读取 {len(pool)} 条简答题答案")
    except Exception as e:
        print(f"读取答案文件失败，改用内置答案池: {e}")

    if not pool:
        pool = [t.strip() for t in FEEDBACK_POOL if t and t.strip()]
        if pool:
            print(f"已使用内置答案池，共 {len(pool)} 条简答题答案")

    _pool_cache = pool
    return _pool_cache


def pick_feedback_text():
    """随机取一条简答题答案。"""
    global _feedback_bag
    pool = get_feedback_pool()
    if not pool:
        # 答案池为空时的兜底文案，可自行替换
        return "FEEDBACK_TEXT_PLACEHOLDER"

    if not FEEDBACK_NO_REPEAT or len(pool) == 1:
        return random.choice(pool)

    if not _feedback_bag:
        _feedback_bag = list(pool)
        random.shuffle(_feedback_bag)
    return _feedback_bag.pop()


async def fill_current_page_questions(page):
    """负责填写当前可见页面上的所有题目"""
    # 1. 模拟更自然的向下渐进式滚动，确保触发所有题目和底部按钮的加载
    for percentage in [0.3, 0.6, 0.9, 1.0]:
        await page.evaluate(f"window.scrollTo(0, document.body.scrollHeight * {percentage});")
        await asyncio.sleep(0.2)
    await page.evaluate("window.scrollTo(0, 0);")  # 滚回顶部开始填题
    await asyncio.sleep(0.3)

    # 获取当前所有的题目块
    questions = await page.query_selector_all(".div_question, .field")

    for q in questions:
        if not await q.is_visible():
            continue

        # 2. 自动搞定简答题（随机填一条答案）
        textarea = await q.query_selector("textarea, input[type='text']")
        if textarea and await textarea.is_visible():
            try:
                val = await textarea.input_value()
                if not val:
                    await textarea.fill(pick_feedback_text())
            except:
                pass
            continue

        # 3. 专门针对第 9 题等量表/矩阵评分题自动化
        rate_options = await q.query_selector_all("a.rate-offlarge")
        if rate_options:
            try:
                for i in range(0, len(rate_options), 5):
                    row_options = rate_options[i:i+5]
                    if row_options:
                        # 检查这行是否已经有选中的（含有 rate-onlarge 类名表示已选）
                        is_selected = False
                        for opt in row_options:
                            cls = await opt.get_attribute("class")
                            if cls and "rate-onlarge" in cls:
                                is_selected = True
                                break

                        if not is_selected:
                            target_opt = random.choice(row_options)
                            await target_opt.scroll_into_view_if_needed(timeout=1000)
                            await target_opt.click(force=True, timeout=1000)
                            await asyncio.sleep(random.uniform(0.1, 0.3))
                continue
            except Exception as e:
                print(f"处理矩阵题时微小摩擦: {e}")

        # 4. 常规单选多选选择器
        options = await q.query_selector_all("a.jqradio, a.jqcheck, label, .wj-radio, .wj-checkbox")
        if options:
            valid_options = [opt for opt in options if await opt.is_visible()]
            if valid_options:
                try:
                    # 简单判断是否已经勾选过，避免多页反复触发
                    is_filled = False
                    for opt in valid_options:
                        cls = await opt.get_attribute("class")
                        if cls and ("checked" in cls or "on" in cls):
                            is_filled = True
                            break

                    if not is_filled:
                        target_opt = random.choice(valid_options)
                        await target_opt.scroll_into_view_if_needed(timeout=1000)
                        await target_opt.click(force=True, timeout=1000)
                except:
                    pass


async def fill_single_survey(browser, submit_count):
    # 配置 Edge 浏览器的 User-Agent 伪装
    context = await browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
        viewport={"width": 1280, "height": 800}
    )
    page = await context.new_page()

    try:
        # 打开网页并等待基础框架加载
        await page.goto(SURVEY_URL, timeout=30000)
        await page.wait_for_selector("#divPowerBy", timeout=10000, state="attached")
        print(f"[{submit_count}/{TARGET_COUNT}] 网页加载成功，开始处理新版多页问卷...")

        page_index = 1
        while True:
            print(f"-> 正在填写第 {page_index} 页...")
            # 自动填写当前页题目
            await fill_current_page_questions(page)

            # 填完题后探底滚动，强制让底部按钮渲染显示
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
            await asyncio.sleep(0.5)

            # 准确定位新版问卷特有的“下一页”按钮元素
            next_page_btn = page.locator('a.button:has-text("下一页")')

            # 模拟人类在点击前的习惯性停顿
            await asyncio.sleep(random.uniform(1, 2))

            # 判断当前是有“下一页”还是到了最后一页
            if await next_page_btn.is_visible():
                await next_page_btn.click(force=True)
                print(f"-> 第 {page_index} 页填完，成功点击【下一页】")
                await asyncio.sleep(2.0)  # 给下一页的题目加载留出缓冲时间
                page_index += 1
            else:
                # 找不到“下一页”按钮，说明来到了最后一页，准备寻找最终的提交按钮
                print(f"-> 未检测到【下一页】按钮，判定已到达最后一页。准备提交...")
                submit_btn = await page.wait_for_selector("#ctlNext", timeout=5000, state="visible")
                await submit_btn.click(force=True)
                await asyncio.sleep(4)  # 等待提交接口完成响应
                print(f"✅ 第 {submit_count} 份成功提交！")
                return True

    except Exception as e:
        print(f"⚠️ 第 {submit_count} 份出错: {e}")
        return False
    finally:
        await context.close()


async def main():
    pool = get_feedback_pool()
    if not pool:
        print("⚠️ 简答题答案池为空，请先在 FEEDBACK_POOL 里写文案，或创建 简答题答案池.txt")
        return

    async with async_playwright() as p:
        # channel="msedge" 会直接调用你电脑里安装好的 Edge 浏览器内核
        browser = await p.chromium.launch(headless=False, channel="msedge")
        success_num = 0
        for i in range(1, TARGET_COUNT + 1):
            if await fill_single_survey(browser, i):
                success_num += 1
            # 既然问卷变长了，每份之间的休息时间也建议稍微拉长，降低被风控概率
            await asyncio.sleep(random.uniform(5, 8))
        await browser.close()
        print(f"🎉 任务结束！成功刷入 {success_num} 份数据。")

if __name__ == "__main__":
    asyncio.run(main())
