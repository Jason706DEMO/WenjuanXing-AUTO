# WenjuanXing-AUTO（V4）

> [!IMPORTANT]
> **项目状态声明：本项目已结束，不再接受任何适配、功能请求或维护更新。**
>
> 现有版本（`v4.1.2`）按现状（AS IS）保留归档，仅供学习与参考。感谢关注。

一个用 Python 和 Playwright 编写的问卷星浏览器自动化项目。当前主力版本为 **V4（Windows 模块化统一版）**，整合了动态比例平衡 / 固定配额、断点续传、外置答案池、拟人填表与静态/动态代理轮换能力，自动探测 Microsoft Edge / Chrome / Chromium。可用于在自己创建或获授权的测试问卷上验证填写流程。

## ⚠️ 免责声明（Disclaimer）

1. 本项目仅供 Python 编程学习、浏览器自动化技术研究及经明确授权的软件测试使用。
2. 使用者应遵守适用法律法规及相关第三方平台服务协议。
3. 禁止用于虚假问卷填报、学术数据造假、恶意刷量、商业欺诈、干扰平台正常运行或其他违法违规活动。
4. 未经授权，不得绕过第三方平台的身份验证、访问控制、频率限制及其他安全机制。
5. 本项目与问卷星官方不存在任何合作、授权或隶属关系。
6. 本项目按现状（AS IS）提供，不作任何明示或默示的保证。使用者应自行评估风险，并依法承担其使用、修改及传播本项目产生的相应责任。
7. 在适用法律允许的范围内，项目作者及贡献者不对因使用或滥用本项目产生的损失承担责任。

本声明不影响 MIT 许可证授予的权利，也不排除依法不得免除的法律责任。

## 目录结构

```text
WenjuanXing-AUTO/
├── main.py                          # V4 统一 CLI 与双击交互入口
├── build_exe.bat                    # Windows 一键打包 .exe 脚本（依赖与缓存全放当前目录）
├── config.example.json              # 脱敏配置模板（首次使用请复制为 config.json）
├── config.json                      # 本地实际配置（已在 .gitignore 中忽略，不提交）
├── core/                            # V4 核心模块（Windows 专用）
│   ├── __init__.py
│   ├── browser.py                   # Windows 浏览器探测回退、反检测注入、代理与轮换管理器
│   ├── quota.py                     # 配额策略（balanced 动态比例平衡 / fixed 固定配额）
│   ├── state.py                     # 打包路径适配、Windows msvcrt 锁、JSON 进度、日志与答案池
│   ├── runner.py                    # SurveyRunner 主执行器（无全局变量、支持安全停止）
│   └── web_ui.py                    # 本地 Web UI 控制面板服务与桌面窗口启动器
├── assets/                          # 前端页面、填表脚本与外部文案池
│   ├── ui.html                      # V4 图形化 Web UI 控制台界面
│   ├── filler.js                    # 独立抽离的整页拟人填表 JS 脚本
│   └── 简答题答案池.txt               # 外部简答题答案池（每行一条）
├── legacy/                          # 历史单文件版本与旧启动器归档（不再维护）
│   ├── v3_rotating_proxy_edge.py    # V3 代理轮换 Edge 版
│   ├── v2.7_fixed_quota_edge.py     # V2.7 固定配额 Edge 版
│   ├── v2.5_cross_platform.py       # V2.5 双端通用单文件版
│   ├── start_macos.command          # 原 macOS 一键启动器
│   ├── v2.5_edge_original.py        # V2.5 原始 Windows Edge 版
│   ├── v2_edge.py                   # V2 早期 Edge 版
│   └── v1_chrome.py                 # V1 初始 Chrome 版
├── requirements.txt                 # Python 依赖清单（playwright、requests、pyinstaller）
├── .gitignore
├── LICENSE
└── README.md
```

## 版本一览

### 当前主力版本

| 版本 | 入口路径 | 适用系统 | 浏览器 | 说明 |
| --- | --- | --- | --- | --- |
| **V4（Windows 模块化统一版）** | [`main.py`](./main.py) + [`core/`](./core/) | Windows | 自动探测 `msedge -> chrome -> chromium` | 唯一当前维护版本：内置图形化 **Web UI 控制台**、整合 `balanced` / `fixed` 双配额策略、断点续传、外置 `filler.js`、无重复答案池、验证与风控冷却、静态/动态代理轮换及 `msvcrt` 单实例锁 |

### 历史归档版本（`legacy/`）

| 版本 | 归档路径 | 原说明（已停止维护，仅供历史参考） |
| --- | --- | --- |
| V3 | [`legacy/v3_rotating_proxy_edge.py`](./legacy/v3_rotating_proxy_edge.py) | 代理轮换 Edge 单文件版（能力已整合至 V4 `core/browser.py`） |
| V2.7 | [`legacy/v2.7_fixed_quota_edge.py`](./legacy/v2.7_fixed_quota_edge.py) | 固定配额 Edge 单文件版（能力已整合至 V4 `core/quota.py`） |
| V2.5 通用版 | [`legacy/v2.5_cross_platform.py`](./legacy/v2.5_cross_platform.py) | 原 Windows / macOS 双端通用单文件版（核心逻辑已模块化至 V4） |
| macOS 启动器 | [`legacy/start_macos.command`](./legacy/start_macos.command) | 原 macOS 双击启动脚本（当前 V4 暂不维护 macOS） |
| V1 / V2 / V2.5 原版 | [`legacy/v1_chrome.py`](./legacy/v1_chrome.py) 等 | 更早期的单文件原型脚本 |

## 快速开始（Windows / PowerShell）

### 1. 安装依赖

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 若本机未安装 Microsoft Edge 或 Chrome，可补充安装 Playwright 内置 Chromium：
> `.\.venv\Scripts\python.exe -m playwright install chromium`

### 2. 初始化本地配置文件

仓库中的 `config.json` 已加入 `.gitignore`，避免个人问卷链接或代理密钥被提交。首次使用前请先复制模板：

```powershell
Copy-Item config.example.json config.json
```

然后编辑 `config.json`，将 `SURVEY_URL` 替换为你的测试问卷链接，并按需调整目标配额、延迟区间与代理配置。

### 3. 运行命令

```powershell
# 预览默认（balanced 动态比例平衡）配额计划，不启动浏览器
py main.py --plan

# 预览 fixed 固定配额模式计划
py main.py --plan --quota-mode fixed

# 测试模式（是 1 份 / 否 1 份，使用独立进度文件）
py main.py --test

# 正式运行（慢速模式 + 动态代理轮换）
py main.py --slow --rotating-proxy
```

> 若已激活虚拟环境，可直接运行 `python main.py --plan` 或 `.\.venv\Scripts\python.exe main.py --plan`。

## 打包独立 `.exe` 与双击运行（Windows）

本项目提供 [`build_exe.bat`](./build_exe.bat)，可在当前项目目录内完成全部环境搭建与单文件打包，**所有虚拟环境（`.venv/`）、pip 缓存（`.pip_cache/`）及 PyInstaller 缓存（`.pyinstaller_cache/`）均保存在当前项目目录，不占用 C 盘空间**。

### 1. 一键打包

直接双击 [`build_exe.bat`](./build_exe.bat)，或在 PowerShell 中运行：

```powershell
.\build_exe.bat
```

打包完成后，项目根目录会生成可直接分发的 `release/` 文件夹，包含：

- `WenjuanXing-AUTO.exe`：独立单文件程序
- `config.json` / `config.example.json`：配置文件与脱敏模板
- `assets/`：填表脚本 `filler.js` 与 `简答题答案池.txt`

> 分发给其他 Windows 电脑时，将整个 `release/` 文件夹一并打包即可；目标电脑只需已安装 Microsoft Edge 或 Chrome，无需安装 Python。进度文件（`运行进度*.json`）与日志（`运行日志.txt`）会自动保存在 `.exe` 同级目录。

### 2. 双击启动（Web UI）与命令行使用

- **直接双击 `WenjuanXing-AUTO.exe`（或运行 `py main.py --ui`）**：会直接打开 **V4 图形化控制面板（Web UI）**，支持在界面中：
  - 编辑并保存 `config.json`（问卷链接、目标配额、历史基数、浏览器与视口、静态/Clash/IP 池代理）；
  - 一键切换 `正式配额` / `测试（1+1）` / `自定义份数`、`balanced` / `fixed` 配额策略与慢速模式；
  - 实时查看投放顺序预览、进度条、ETA 与彩色运行日志，并支持 **安全停止（保存当前进度）**；
  - 弹窗在线编辑 `assets/简答题答案池.txt`。
- **命令行数字菜单**：若更喜欢终端菜单，可运行 `.\release\WenjuanXing-AUTO.exe --menu` 或 `py main.py --menu`。
- **纯浏览器打开 UI**：如不希望弹出独立桌面窗口，可加 `--browser-ui` 参数用系统浏览器打开控制台。
- **带命令行参数运行**：所有原 CLI 参数完全保留，例如：

```powershell
.\release\WenjuanXing-AUTO.exe --plan
.\release\WenjuanXing-AUTO.exe --test
.\release\WenjuanXing-AUTO.exe --slow --quota-mode fixed --rotating-proxy
```

## 常用命令行参数（V4 `main.py`）

| 参数 | 说明 |
| --- | --- |
| `--plan` | 仅打印配额与运行配置，不启动浏览器 |
| `--quota-mode balanced\|fixed` | 切换配额调度模式：`balanced`（动态比例平衡）或 `fixed`（固定配额顺序） |
| `--test` | 测试跑（是 1 份 / 否 1 份，使用独立进度文件） |
| `--yes N` / `--no N` | 自定义本次运行份数（使用独立自定义进度文件，不覆盖正式进度） |
| `--slow` | 慢速模式（默认份间间隔 20~35 秒，可在 `config.json` 调整） |
| `--browser auto\|msedge\|chrome\|chromium` | 指定浏览器通道，默认 `auto`（探测顺序：`msedge -> chrome -> chromium`） |
| `--height 900` | 自定义浏览器视口高度（默认 `900`） |
| `--proxy http://127.0.0.1:7897` | 指定静态代理地址 |
| `--rotating-proxy` | 启用动态代理轮换（按 `config.json` 的 `proxy.rotating` 切换 Clash 节点或提取 IP 池） |
| `--batch N --rest 600` | 每跑 N 份休息指定秒数 |
| `--reset` | 清空当前模式的进度文件后重新开始 |
| `--wait-captcha 180` | 人工过验证码的最大等待秒数（`0` 表示不等） |
| `--no-captcha` | 关闭验证码检测 |
| `--config path/to/config.json` | 指定自定义配置文件路径 |

## 测试与数据规范

仅在自己创建或明确获授权的测试问卷中验证功能。测试记录应与正式调查数据隔离，不得将自动生成的答卷作为真实受访者数据使用。遵守平台规则，不绕过访问限制或验证机制。请勿将账号凭据、API 密钥或真实受访者个人信息提交到公开仓库。

## 许可证

本项目采用 [MIT 许可证](./LICENSE)。Copyright (c) 2026 Jason706DEMO.
