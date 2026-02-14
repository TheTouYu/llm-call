#!/bin/bash
cd /home/h/llm-call || exit 1

# 停止旧进程
if [ -f run/server.pid ]; then
    pid=$(cat run/server.pid)
    if kill -0 $pid 2>/dev/null; then
        echo "Stopping process $pid"
        kill $pid
        sleep 2
    fi
fi

# 启动新进程
echo "Starting new process..."
./run.sh
echo "Done."
