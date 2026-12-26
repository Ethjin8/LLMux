#!/bin/bash

# Always work from repo root
cd "$(dirname "$0")/.."

# Create directories to store results
mkdir -p logs/slots results

ready() { curl -sf -m 2 127.0.0.1:$1/health > /dev/null; }

# Start the workers, each in its own process group (set -m), so Ctrl+C stops this script but not them
# Model: Llama 3.2 1B Instruct
  # -np 2 = 2 slots per worker
  # --cache-ram 0 = worker only remembers what's in slots (no backup copy in RAM)
  # first start downloads the model
set -m
for p in 8100 8101 8102 8103; do
  ready $p && continue    # skip ports that already have a running worker
  nohup llama-server -hf bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M --port $p -np 2 -c 8192 \
    --slot-save-path logs/slots --cache-ram 0 > logs/worker_$p.log 2>&1 &
  pids[$p]=$!
  disown    # don't print a "Killed" message if we stop it below
done
set +m

# Report on each worker once it's ready, has quit, or the shared 5 minutes run out
echo "Waiting for the workers to load (the first run also downloads the model)..."
SECONDS=0    # bash counts this up by itself
failed=0
for p in 8100 8101 8102 8103; do
  until ready $p || ! kill -0 ${pids[$p]} 2> /dev/null || [ $SECONDS -ge 300 ]; do
    sleep 1
  done

  if ready $p; then
    echo "Worker $p: ok"
  elif kill -9 ${pids[$p]} 2> /dev/null; then    # only works if it was still running
    echo "Worker $p: ERROR, not ready after 5 minutes, so it was stopped (see logs/worker_$p.log)"
    failed=$((failed + 1))
  else
    echo "Worker $p: ERROR, quit while loading (see logs/worker_$p.log)"
    failed=$((failed + 1))
  fi
done

if [ $failed -gt 0 ]; then
  echo "$failed of 4 workers failed. Fix the problem, then run this script again to start the missing ones."
  exit 1
fi
