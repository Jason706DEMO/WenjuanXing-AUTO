import asyncio
import random
import urllib.parse
import requests
from playwright.async_api import async_playwright

# ==================== 配置区域 ====================
SURVEY_URL = "https://v.wjx.cn/vm/PX9zmvr.aspx"  # 问卷链接
TARGET_COUNT = 2  # 期望成功刷入的份数（测试无误后再调大）

# Clash Verge 代理配置（请根据你的 Clash Verge 界面设置核对以下四项）
CLASH_PROXY_PORT = 7897  # Clash Verge 混合端口（Mixed Port）
CLASH_API_URL = "http://127.0.0.1:9097"  # 外部控制地址（External Controller）
CLASH_SECRET = "set-your-secret"  # 外部控制密钥（如果设置了就填在引号里，没设保持空字符串）
PROXY_GROUP_NAME = "节点选择"  # 你的策略组名称（如 节点选择、PROXY 等，需与界面完全一致）
# =================================================

# ==================== 动态文案生成配置 ====================
POOL_START = ["拼多多上", "平时在PDD", "经常在拼多多上", "和舍友一起用拼多多", "感觉拼多多"]
POOL_CORE = [
    "买生活用品和零食真的很便宜，配送速度也挺快的",
    "拼单买点小东西性价比很高，非常适合学生党",
    "买数码配件或者百亿补贴的东西挺划算的，质量也有保障",
    "虽然有些衣服质量一般，但胜在价格足够便宜",
    "搞活动的时候满减力度很大，能省下不少生活费",
    "售后服务处理得挺快，退换货比较方便，不揪心"
]
POOL_END = ["，完全够用了。", "，整体挺满意的。", "，体验还可以。", "，推荐给身边的同学了。", "，性价比确实高。"]

def generate_unique_feedback():
    """动态生成避免查重的反馈文案"""
    return f"{random.choice(POOL_START)}{random.choice(POOL_CORE)}{random.choice(POOL_END)}"
# =========================================================

def switch_random_clash_node():
    """自动识别策略组并随机切换一个可用节点"""
    headers = {"Authorization": f"Bearer {CLASH_SECRET}"} if CLASH_SECRET else {}
    
    try:
        # 1. 直接拉取 Clash 中所有的策略组信息
        all_res = requests.get(f"{CLASH_API_URL}/proxies", headers=headers, timeout=5)
        all_res.raise_for_status()
        proxies_data = all_res.json().get("proxies", {})
        
        # 优先匹配配置的 PROXY_GROUP_NAME，找不到则自动模糊匹配包含“节点选择”或“Proxy”的 Selector 组
        target_group = None
        if PROXY_GROUP_NAME in proxies_data:
            target_group = PROXY_GROUP_NAME
        else:
            for name, info in proxies_data.items():
                if info.get("type") == "Selector" and ("节点选择" in name or "PROXY" in name.upper() or "SELECT" in name.upper()):
                    target_group = name
                    break
                    
        if not target_group:
            selector_groups = [k for k, v in proxies_data.items() if v.get("type") == "Selector"]
            print(f"⚠️ 未自动匹配到主策略组，当前可用的选择组有: {selector_groups}")
            return False

        # 2. 从匹配到的策略组中提取并过滤真实节点
        all_nodes = proxies_data[target_group].get("all", [])
        exclude_keywords = ["自动选择", "故障转移", "DIRECT", "REJECT", "剩余流量", "套餐到期", "官网", "网址"]
        valid_nodes = [n for n in all_nodes if not any(k in n for k in exclude_keywords)]
        
        if not valid_nodes:
            print(f"⚠️ 策略组【{target_group}】下未找到可用节点")
            return False

        # 3. 发送 PUT 请求切换节点
        target_node = random.choice(valid_nodes)
        encoded_group = urllib.parse.quote(target_group)
        put_res = requests.put(f"{CLASH_API_URL}/proxies/{encoded_group}", headers=headers, json={"name": target_node}, timeout=5)
        if put_res.status_code == 204:
            print(f"🌐 已成功将【{target_group}】切换为: 【{target_node}】")
            return True
    except Exception as e:
        print(f"⚠️ 切换 Clash 节点失败: {e}")
    return False

async def fill_current_page_questions(page):
    """负责填写当前可见页面上的所有题目"""
    # 渐进式平滑滚动，触发懒加载
    for percentage in [0.3, 0.7, 1.0]:
        await page.evaluate(f"window.scrollTo(0, document.body.scrollHeight * {percentage});")
        await asyncio.sleep(0.3)
    await page.evaluate("window.scrollTo(0, 0);")
    await asyncio.sleep(0.3)

    questions = await page.query_selector_all(".div_question, .field")
    
    for q in questions:
        if not await q.is_visible():
            continue
            
        # 1. 简答题/填空题
        textarea = await q.query_selector("textarea, input[type='text']")
        if textarea and await textarea.is_visible():
            try:
                val = await textarea.input_value()
                if not val:
                    await textarea.fill(generate_unique_feedback())
                    await asyncio.sleep(random.uniform(0.5, 1.0))
            except:
                pass
            continue

        # 2. 矩阵量表评分题（如第 9 题）
        rate_options = await q.query_selector_all("a.rate-offlarge")
        if rate_options:
            try:
                for i in range(0, len(rate_options), 5):
                    row_options = rate_options[i:i+5]
                    if row_options:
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
                            await asyncio.sleep(random.uniform(0.2, 0.5))
                continue 
            except Exception as e:
                print(f"处理矩阵题摩擦: {e}")

        # 3. 多选题（复选框判断，随机选 2-3 个）
        checkboxes = await q.query_selector_all("a.jqcheck, .wj-checkbox")
        if checkboxes:
            valid_cbs = [cb for cb in checkboxes if await cb.is_visible()]
            if valid_cbs:
                try:
                    already_checked = any(["checked" in (await cb.get_attribute("class") or "") for cb in valid_cbs])
                    if not already_checked:
                        pick_num = min(len(valid_cbs), random.randint(2, 3))
                        for cb in random.sample(valid_cbs, pick_num):
                            await cb.scroll_into_view_if_needed(timeout=1000)
                            await cb.click(force=True, timeout=1000)
                            await asyncio.sleep(random.uniform(0.2, 0.4))
                except:
                    pass
            continue

        # 4. 常规单选题
        radios = await q.query_selector_all("a.jqradio, .wj-radio, label")
        if radios:
            valid_radios = [r for r in radios if await r.is_visible()]
            if valid_radios:
                try:
                    is_filled = any(["checked" in (await r.get_attribute("class") or "") or "on" in (await r.get_attribute("class") or "") for r in valid_radios])
                    if not is_filled:
                        target_opt = random.choice(valid_radios)
                        await target_opt.scroll_into_view_if_needed(timeout=1000)
                        await target_opt.click(force=True, timeout=1000)
                        await asyncio.sleep(random.uniform(0.2, 0.5))
                except:
                    pass

async def fill_single_survey(browser, submit_count):
    # 每次填写前先切换一次 Clash 节点
    switch_random_clash_node()
    await asyncio.sleep(1.0)

    context = await browser.new_context(
        proxy={"server": f"http://127.0.0.1:{CLASH_PROXY_PORT}"},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
        viewport={"width": 1280, "height": 800}
    )
    page = await context.new_page()
    
    try:
        await page.goto(SURVEY_URL, timeout=45000)
        await page.wait_for_selector(".div_question, .field, #divPowerBy", timeout=15000)
        print(f"[{submit_count}/{TARGET_COUNT}] 问卷加载完成，开始作答...")
        
        page_index = 1
        while True:
            print(f"-> 正在填写第 {page_index} 页...")
            await fill_current_page_questions(page)
            
            # 滚到底部准备翻页或提交
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
            await asyncio.sleep(random.uniform(1.0, 1.8))

            # 兼容性匹配：优先文本判定“下一页”与“提交”
            next_btn = page.locator('#ctlNext:has-text("下一页"), a:has-text("下一页"), input[value="下一页"]')
            submit_btn = page.locator('#ctlNext:has-text("提交"), a:has-text("提交"), input[value="提交"], #ctlNext')

            if await next_btn.is_visible():
                await next_btn.click(force=True)
                print(f"-> 第 {page_index} 页填写完毕，点击【下一页】")
                page_index += 1
                # 等待下一页题目渲染完成
                await page.wait_for_selector(".div_question, .field", timeout=10000)
                await asyncio.sleep(1.0)
            else:
                print("-> 到达问卷末页，准备提交...")
                if await submit_btn.is_visible():
                    await submit_btn.click(force=True)
                    # 预留处理与接口响应时间（若出现滑块可在此时手动划过）
                    await asyncio.sleep(4.0)
                    print(f"✅ 第 {submit_count} 份提交成功！")
                    return True
                else:
                    print("⚠️ 未找到提交按钮，可能已被阻断或未填全。")
                    return False

    except Exception as e:
        print(f"⚠️ 第 {submit_count} 份出错: {e}")
        return False
    finally:
        await context.close()

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, channel="msedge")
        success_num = 0
        for i in range(1, TARGET_COUNT + 1):
            if await fill_single_survey(browser, i):
                success_num += 1
            # 降低高频提交触发智能验证码的几率
            sleep_gap = random.uniform(5, 9)
            print(f"等待 {sleep_gap:.1f} 秒后开始下一份...")
            await asyncio.sleep(sleep_gap)
        await browser.close()
        print(f"🎉 任务完成！共计成功录入 {success_num} 份数据。")

if __name__ == "__main__":
    asyncio.run(main())