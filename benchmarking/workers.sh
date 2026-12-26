#!/bin/bash

# Always work from repo root
cd "$(dirname "$0")/.."

# Create directories to store results
mkdir -p logs/slots results

# Install models (Llama 3.2 1B Instruct)
  # -np 2 = 2 slots per worker
  # --cache-ram 0 = worker only remembers what's in slots (no backup copy in RAM)
  # first start downloads the model
for p in 8100 8101 8102 8103; do
  curl -sf 127.0.0.1:$p/health > /dev/null && continue    # skip ports that already have a running worker
  nohup llama-server -hf bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M --port $p -np 2 -c 8192 \
    --slot-save-path logs/slots --cache-ram 0 > logs/worker_$p.log 2>&1 &
done
