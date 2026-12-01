# WenjuanXing-AUTO

一个用 Python 和 Playwright 编写的问卷星浏览器自动化项目，包含 Chrome 和 Microsoft Edge 的脚本。可用于在自己创建或获授权的测试问卷上验证填写流程。

## ⚠️ 免责声明（Disclaimer）

1. 本项目仅供 Python 编程学习、浏览器自动化技术研究及经明确授权的软件测试使用。
2. 使用者应遵守适用法律法规及相关第三方平台服务协议。
3. 禁止用于虚假问卷填报、学术数据造假、恶意刷量、商业欺诈、干扰平台正常运行或其他违法违规活动。
4. 未经授权，不得绕过第三方平台的身份验证、访问控制、频率限制及其他安全机制。
5. 本项目与问卷星官方不存在任何合作、授权或隶属关系。
6. 本项目按现状（AS IS）提供，不作任何明示或默示的保证。使用者应自行评估风险，并依法承担其使用、修改及传播本项目产生的相应责任。
7. 在适用法律允许的范围内，项目作者及贡献者不对因使用或滥用本项目产生的损失承担责任。

本声明不影响 MIT 许可证授予的权利，也不排除依法不得免除的法律责任。

## 脚本版本

| 版本 | 脚本文件 | 说明 |
| --- | --- | --- |
| V1 | [`wenjuanxing_auto_v1_chrome`](./wenjuanxing_auto_v1_chrome) | Chrome 版 |
| V2 | [`wenjuanxing_auto_v2_edge`](./wenjuanxing_auto_v2_edge) | Microsoft Edge 版 |
| V2.5 | [`wenjuanxing_auto_v2_5_edge.py`](./wenjuanxing_auto_v2_5_edge.py) | Microsoft Edge 版，支持外部简答题答案池 |
| V2.7 | [`wenjuanxing_auto_v2_7_fixed_quota_edge.py`](./wenjuanxing_auto_v2_7_fixed_quota_edge.py) | Microsoft Edge 固定配额版 |
| V3 | [`wenjuanxing_auto_v3_edge_rotating_proxy.py`](./wenjuanxing_auto_v3_edge_rotating_proxy.py) | Microsoft Edge 代理轮换版，额外依赖 `requests` |

## 部署环境要求

### 1. 系统与硬件

| 项目 | 建议配置 |
| --- | --- |
| 操作系统 | Windows 11 64 位；Windows 10 需确认浏览器及依赖仍受支持 |
| CPU | 双核及以上 |
| 内存 | 4 GB 起步，推荐 8 GB 及以上 |
| 磁盘 | 建议预留 2 GB 可用空间 |
| Python | 推荐 Python 3.11 或 3.12（64 位） |
| 图形环境 | 可正常打开桌面浏览器 |
| 网络 | 能访问 PyPI、浏览器下载站点及获授权的测试环境 |

以上硬件和 Python 版本为部署建议，尚未进行最低配置基准测试。macOS 和 Linux 的兼容性尚未验证。当前脚本使用有界面浏览器模式，纯命令行服务器及移动端不属于已验证的部署环境。

### 2. 浏览器与依赖

| 版本 | 浏览器通道 | Python 第三方库 |
| --- | --- | --- |
| V1 | Chrome（chrome） | playwright |
| V2 | Edge（msedge） | playwright |
| V2.5 | Edge（msedge） | playwright |
| V2.7 | Edge（msedge） | playwright |
| V3 | Edge（msedge） | playwright、requests |

请从 [Chrome 官网](https://www.google.com/chrome/) 或 [Edge 官网](https://www.microsoft.com/edge) 安装对应的桌面浏览器。Playwright 自带的 Chromium 与脚本指定的 Chrome / Edge 通道并不完全等价。

`asyncio`、`random`、`os` 和 `urllib.parse` 属于 Python 标准库，无需单独安装。Git 为可选工具，GPU、Node.js 和数据库均非基础 Python 环境的必需组件。

### 3. Python 环境准备（Windows）

从 [Python 官网](https://www.python.org/downloads/) 下载 Python，安装时建议勾选 Add Python to PATH。

在 PowerShell 中检查 Python：

```powershell
python --version
python -m pip --version
```

建议在独立的虚拟环境中管理项目依赖。在项目目录下执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install playwright requests
```

其中 requests 仅为 V3 的额外依赖。仓库目前未提供锁定版本的 requirements.txt，因此上述命令安装的是当时可用的兼容版本，并非经过完整回归测试的固定版本组合。

### 4. 环境自检

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -c "import playwright, requests; print('Dependencies OK')"
```

确认对应浏览器能够正常手动启动。`wenjuanxing_auto_v1_chrome` 和 `wenjuanxing_auto_v2_edge` 保留了原文件没有 `.py` 后缀的形式；运行时可将路径直接传给 Python，使用编辑器时也可将本地副本保存为 UTF-8 编码的 Python 文件。

### 5. 常见环境问题

| 问题 | 排查建议 |
| --- | --- |
| python 无法识别 | 检查 Python 安装及 PATH，重新打开终端 |
| No module named playwright / requests | 检查依赖是否安装在当前 Python 虚拟环境 |
| 浏览器 executable 不存在 | 确认已安装对应的 Chrome 或 Edge |
| 浏览器无法打开 | 检查桌面会话、浏览器安装及系统权限 |
| pip 下载失败 | 检查网络连接及软件源可用性 |
| 中文乱码 | 使用 UTF-8 编码保存源码 |

### 6. 测试与数据规范

仅在自己创建或明确获授权的测试问卷中验证功能。测试记录应与正式调查数据隔离，不得将自动生成的答卷作为真实受访者数据使用。遵守平台规则，不绕过访问限制或验证机制。请勿将账号凭据、API 密钥或真实受访者个人信息提交到公开仓库。

## 许可证

本项目采用 [MIT 许可证](./LICENSE)。Copyright (c) 2026 Jason706DEMO。
