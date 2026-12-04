#!/bin/bash
set -e

cd "$(dirname "$0")"

SCRIPT="wenjuanxing_auto_v2_5_macos.py"

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ 未检测到 python3，请先安装 Python 3（例如：brew install python 或从 python.org 下载）。"
  read -p "按回车键退出..."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "📦 首次运行，正在创建虚拟环境 .venv ..."
  python3 -m venv .venv
fi

source .venv/bin/activate

if ! python3 -c "import playwright" >/dev/null 2>&1; then
  echo "📥 正在安装 playwright ..."
  pip install -U playwright
fi

echo "🚀 启动脚本：$SCRIPT"
python3 "$SCRIPT" "$@"
echo ""
read -p "运行结束，按回车键关闭窗口..."
