# WenjuanXing-AUTO

一个用 Python 和 Playwright 编写的问卷星浏览器自动化项目，支持 Windows 与 macOS（Chrome / Microsoft Edge / Chromium）。可用于在自己创建或获授权的测试问卷上验证填写流程。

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
├── scripts/                         # 当前主力版本
│   ├── v2.5_cross_platform.py       # 推荐：Windows / macOS 双端通用版（自动探测浏览器 + 断点续传）
│   ├── start_macos.command          # macOS 一键启动器（自动建虚拟环境并运行 v2.5）
│   ├── v2.7_fixed_quota_edge.py     # 固定配额 Edge 版
│   └── v3_rotating_proxy_edge.py    # 代理轮换 Edge 版（额外依赖 requests）
├── assets/                          # 外部配置与文案模板
│   └── 简答题答案池.txt               # 外部简答题答案池（每行一条）
├── legacy/                          # 历史早期版本归档
│   ├── v1_chrome.py                 # V1 初始 Chrome 版
│   ├── v2_edge.py                   # V2 早期 Edge 版
│   └── v2.5_edge_original.py        # V2.5 原始 Windows Edge 版
├── requirements.txt                 # Python 依赖清单
├── .gitignore
├── LICENSE
└── README.md
```

## 脚本版本一览

| 版本 | 脚本路径 | 适用系统 | 浏览器 | 说明 |
| --- | --- | --- | --- | --- |
| **V2.5 通用版（推荐）** | [`scripts/v2.5_cross_platform.py`](./scripts/v2.5_cross_platform.py) | Windows / macOS | 自动探测 Chrome / Edge / Chromium | 支持配额控制、断点续传、外置答案池、验证提醒与防重复实例锁 |
| V2.7 | [`scripts/v2.7_fixed_quota_edge.py`](./scripts/v2.7_fixed_quota_edge.py) | Windows | Edge (`msedge`) | 固定配额 Edge 版 |
| V3 | [`scripts/v3_rotating_proxy_edge.py`](./scripts/v3_rotating_proxy_edge.py) | Windows | Edge (`msedge`) | 代理轮换版，额外依赖 `requests` |
| V1 / V2 / V2.5 原版 | [`legacy/`](./legacy/) | Windows | Chrome / Edge | 早期历史版本归档 |

## 快速开始

### Windows（PowerShell）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 预览配额计划（不启动浏览器）
.\.venv\Scripts\python.exe scripts\v2.5_cross_platform.py --plan

# 测试模式（是 1 份 / 否 1 份）
.\.venv\Scripts\python.exe scripts\v2.5_cross_platform.py --test
```

> 如使用 V3 代理轮换版，请额外执行 `pip install requests`。

### macOS

方式一：直接双击 [`scripts/start_macos.command`](./scripts/start_macos.command)（若首次提示无权限，在终端执行一次 `chmod +x scripts/start_macos.command`）。

方式二：终端手动运行：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 默认自动优先启动 Chrome，找不到则回退 Edge / Chromium
python3 scripts/v2.5_cross_platform.py --test

# 长跑时可加 caffeinate 防止系统休眠
caffeinate -i python3 scripts/v2.5_cross_platform.py --slow
```

## 常用命令行参数（V2.5 通用版）

| 参数 | 说明 |
| --- | --- |
| `--plan` | 仅打印配额与运行配置，不启动浏览器 |
| `--test` | 测试跑（是 1 份 / 否 1 份，使用独立进度文件） |
| `--yes N` / `--no N` | 自定义本次运行份数（使用独立自定义进度文件，不覆盖正式进度） |
| `--slow` | 慢速模式（份间间隔 20~35 秒） |
| `--browser auto\|chrome\|msedge\|chromium` | 指定浏览器通道 |
| `--height 760` | 自定义浏览器视口高度（默认 macOS 760 / Windows 900） |
| `--proxy http://127.0.0.1:7897` | 指定代理地址 |
| `--batch N --rest 600` | 每跑 N 份休息指定秒数 |
| `--reset` | 清空当前模式的进度文件后重新开始 |

## 测试与数据规范

仅在自己创建或明确获授权的测试问卷中验证功能。测试记录应与正式调查数据隔离，不得将自动生成的答卷作为真实受访者数据使用。遵守平台规则，不绕过访问限制或验证机制。请勿将账号凭据、API 密钥或真实受访者个人信息提交到公开仓库。

## 许可证

本项目采用 [MIT 许可证](./LICENSE)。Copyright (c) 2026 Jason706DEMO.
