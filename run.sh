#!/bin/bash
cd /home/h/llm-call || exit 1
mkdir -p logs run

UV_BIN="$(command -v uv)"
PORT=${PORT:-8000}   # 从环境变量获取端口，默认8000

# 启动服务（后台）
nohup /bin/bash -lc "cd /home/h/llm-call; set -a; source .env; set +a; $UV_BIN run uvicorn app.main:app --host 0.0.0.0 --port $PORT" > "logs/server-$PORT.out" 2>&1 < /dev/null &

PID=$!
echo $PID > run/server.pid
disown

# 健康检查
echo "等待服务启动并健康（端口 $PORT）..."
for i in {1..5}; do  # 最多等待60秒（30*2秒）
    sleep 2
    # 检查 HTTP 状态码是否为200（可根据需要改为检查响应内容）
    if curl -s -o /dev/null -w "%{http_code}" http://localhost:$PORT/health | grep -q "200"; then
        echo "服务已健康，PID: $PID"
        exit 0
    fi
done

echo "错误：服务未能及时变为健康状态" >&2
kill $PID  # 超时后终止服务
exit 1
