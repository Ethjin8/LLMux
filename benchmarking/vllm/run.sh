#!/bin/bash

# Benchmark vLLM's router with one policy. The workers must already be running (see workers.sh).
#   Usage:   ./benchmarking/vllm/run.sh <policy> [cache threshold]
#   Example: ./benchmarking/vllm/run.sh cache_aware 0.5
#   Pauses:  THINK_TIME=6 ./benchmarking/vllm/run.sh cache_aware 0.5
policy=$1       # e.g. cache_aware or least_load
threshold=$2    # optional, for cache_aware (vLLM's default is 0.3)

# Always work from repo root
cd "$(dirname "$0")/../.."
mkdir -p logs results

if [ -z "$policy" ]; then
  echo "Usage: ./benchmarking/vllm/run.sh <policy> [cache threshold]"
  exit 1
fi

name="vllm_${policy}${threshold:+_$threshold}"
log="logs/router_$name.log"

# Don't measure a router or adapters that were already running
for port in 8110 8111 8112 8113 8400; do
  if curl -s 127.0.0.1:$port/health > /dev/null; then
    echo "Port $port is already in use. Stop what's running there, then try again."
    exit 1
  fi
done

# Clear every worker's cache so each run starts cold
for p in 8100 8101 8102 8103; do for s in 0 1; do
  if ! curl -sf -X POST "127.0.0.1:$p/slots/$s?action=erase" > /dev/null; then
    echo "Worker $p isn't ready. Start the workers with ./benchmarking/workers.sh"
    exit 1
  fi
done; done

# Stop everything started below whenever this script ends
trap 'kill $(jobs -p) 2> /dev/null; wait 2> /dev/null' EXIT

# 1. Start one adapter per worker (8110 -> 8100, ...)
for i in 0 1 2 3; do
  python benchmarking/vllm/adapter.py --worker http://127.0.0.1:810$i --port 811$i \
    > logs/adapter_811$i.log 2>&1 &
done
for i in 0 1 2 3; do
  if ! curl -sf --retry 20 --retry-delay 1 --retry-connrefused 127.0.0.1:811$i/health > /dev/null; then
    echo "Adapter 811$i didn't start (see logs/adapter_811$i.log)"
    exit 1
  fi
done

# 2. Start the router in Docker (host.docker.internal = this Mac, seen from the container)
echo "Starting vllm ($policy)..."
mac=http://host.docker.internal
docker run --rm --init -p 127.0.0.1:8400:8400 -p 127.0.0.1:29000:29000 llmux-vllm-router \
  --worker-urls $mac:8110 $mac:8111 $mac:8112 $mac:8113 \
  --policy $policy ${threshold:+--cache-threshold $threshold} \
  --host 0.0.0.0 --port 8400 --prometheus-host 0.0.0.0 > $log 2>&1 &
router_pid=$!

until curl -sf 127.0.0.1:8400/health > /dev/null; do
  if ! kill -0 $router_pid 2> /dev/null; then
    echo "The router failed to start:"
    tail -n 5 $log
    exit 1
  fi
  sleep 1
done

# 3. Run 16 five-turn chats, 8 at a time (keep these settings the same as in benchmarking/run.sh)
echo "Running the benchmark (about a minute)..."
python loadgen/traffic.py --url http://127.0.0.1:8400 --chats 16 --turns 5 --concurrency 8 \
  --seed 0 --think-time ${THINK_TIME:-0} --label $name --out results/$name.csv || exit 1

# How the router made its choices (missing_tokens = it never compared prompts)
curl -s 127.0.0.1:29000/metrics | grep '^vllm_router_prefix_routing_decisions_total'

echo "Finished vllm $policy benchmark"
