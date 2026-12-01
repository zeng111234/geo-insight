#!/bin/sh
# 双击或在终端运行本文件即可启动 GEO Insight。
# 它只做一件事：切到本文件所在目录，然后调用 start.sh。
cd "$(dirname "$0")" || exit 1
exec sh ./start.sh "$@"
