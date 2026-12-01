#!/bin/sh
# GEO Insight 启动脚本（Linux / 鸿蒙电脑 终端用）
#
# 用法：把整个文件夹拷到目标机器，打开终端，进入该文件夹后执行：
#     sh start.sh
#
# 前提：机器上要有 Python 3.11+（鸿蒙应用市场搜「Python 安装器」可一键装 3.12）。
# 三方库（starlette/uvicorn/multipart）不需要 pip 安装——已随仓库放在 backend/vendor。

set -e
cd "$(dirname "$0")"

# 找 python：优先 python3，其次 python；版本必须 >= 3.11
PY=""
for cand in python3 python python3.13 python3.12 python3.11; do
    if command -v "$cand" >/dev/null 2>&1; then
        ver=$("$cand" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "0.0")
        major=${ver%%.*}
        minor=${ver##*.}
        if [ "$major" -ge 3 ] && [ "$minor" -ge 11 ]; then
            PY="$cand"
            break
        fi
    fi
done

if [ -z "$PY" ]; then
    echo ""
    echo "  没有找到 Python 3.11 或更高版本。"
    echo "  鸿蒙电脑：打开「应用市场」搜索「Python 安装器」安装即可（自带 3.12）。"
    echo "  其它 Linux：用包管理器装 python3.11+（如 apt install python3.12）。"
    echo ""
    exit 1
fi

echo "使用解释器：$PY ($($PY --version 2>&1))"
echo "依赖来源：backend/vendor（无需 pip 安装）"
echo ""

# 默认绑 0.0.0.0，方便同一网络的其它设备访问；本机用 127.0.0.1 也能开
GEO_AUTH_REQUIRED=0
GEO_HOST="${GEO_HOST:-0.0.0.0}"
export GEO_AUTH_REQUIRED GEO_HOST

exec "$PY" backend/run.py "$@"
