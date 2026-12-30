#!/bin/bash

# Benchmark one router with one policy. The workers must already be running (see workers.sh).
# For vLLM's router, use vllm/run.sh.
#   Usage:   ./benchmarking/run.sh <router> <policy>
#   Example: ./benchmarking/run.sh llmux round_robin
#   Pauses:  THINK_TIME=6 ./benchmarking/run.sh llmux round_robin
router=$1    # llmux or sglang
policy=$2    # e.g. round_robin

# Always work from repo root
cd "$(dirname "$0")/.."
mkdir -p logs results

if [ -z "$policy" ]; then
  echo "Usage: ./benchmarking/run.sh <llmux|sglang> <policy>"
  exit 1
fi

# The routers differ only in port, start command, and what they call their list of workers
if [ "$router" = "llmux" ]; then
  port=8300
  start="python -m router.server --workers"
elif [ "$router" = "sglang" ]; then
  port=8200
  start="python -m sglang_router.launch_router --worker-urls"
else
  echo "Unknown router: $router (use llmux or sglang)"
  exit 1
fi

name="${router}_${policy}"
log="logs/router_$name.log"

# Don't measure a router that was already running: it may have another policy or old state
if curl -s 127.0.0.1:$port/health > /dev/null; then
  echo "Port $port is already in use. Stop the router running there, then try again."
  exit 1
fi

# Clear every worker's cache so each run starts cold
for p in 8100 8101 8102 8103; do for s in 0 1; do
  if ! curl -sf -X POST "127.0.0.1:$p/slots/$s?action=erase" > /dev/null; then
    echo "Worker $p isn't ready. Start the workers with ./benchmarking/workers.sh"
    exit 1
  fi
done; done

# Start a fresh router in the background, and stop it whenever this script ends
$start http://127.0.0.1:8100 http://127.0.0.1:8101 http://127.0.0.1:8102 http://127.0.0.1:8103 \
  --policy $policy --host 127.0.0.1 --port $port > $log 2>&1 &
router_pid=$!
trap 'kill $router_pid 2> /dev/null; wait $router_pid 2> /dev/null' EXIT

# Wait until the router answers. If it quits instead (e.g. unknown policy), show why.
echo "Starting $router ($policy)..."
until curl -sf 127.0.0.1:$port/health > /dev/null; do
  if ! kill -0 $router_pid 2> /dev/null; then
    echo "The router failed to start:"
    tail -n 5 $log
    exit 1
  fi
  sleep 1
done

# Run 16 five-turn chats, 8 at a time
echo "Running the benchmark (about a minute)..."
python loadgen/traffic.py --url http://127.0.0.1:$port --chats 16 --turns 5 --concurrency 8 \
  --seed 0 --think-time ${THINK_TIME:-0} --label $name --out results/$name.csv || exit 1

echo "Finished $router $policy benchmark"
