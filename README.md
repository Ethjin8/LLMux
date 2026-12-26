<h1 align="center">LLMux</h1>

<p align="center">
  A KV-cache-aware inference router for LLMs that routes requests by prompt-prefix overlap to cut
  response time, inspired by production systems like <a href="https://github.com/sgl-project/sglang">SGLang</a>.
</p>

## Overview
LLMs don't remember conversations. Every time you send a message, the chat app sends the entire conversation so far, and the model reads all of it again before it starts replying. 

To skip the rereading, each **worker** (one running copy of the model) keeps a **KV cache**: the model's saved work on text it has already read. But each worker only has its own cache, and typical load balancers ignore this, sending messages to workers that have never seen the conversation.

LLMux is a **load balancer** that knows what each worker has cached. It tracks which conversations each worker has recently read and sends every request to the worker that already holds the longest matching start of its prompt. If that worker is overloaded, LLMux trades some cache reuse for a shorter queue. The result is faster replies from the same hardware.

## Results

- **Worker:** one [llama.cpp](https://github.com/ggml-org/llama.cpp) `llama-server` process; several can run on one machine
- **Slot:** space inside a worker for one conversation, with its own KV cache

**Setup**
- One MacBook (Apple M4, 16 GB) runs everything: router, traffic generator, workers
- 4 workers × 2 slots, Llama 3.2 1B Instruct (4-bit)
- All workers share one GPU → absolute times are machine-specific; the router comparison carries over

**Workload**
- 16 chats × 5 turns, 8 chats at a time
- All caches cleared before each run

| Router | Median TTFT\* | Slowest 10% TTFT\* | Median chat time | Prompt reused\* | Whole run |
|---|---|---|---|---|---|
| SGLang (round-robin) | 1.64 s | ≥ 4.57 s | 18.1 s | 34.7% | 40.1 s |
| LLMux (round-robin) | 1.73 s | ≥ 3.42 s | 18.6 s | 28.1% | 43.2 s |

- **TTFT** (time to first token): how long until the reply starts appearing
- **Prompt reused:** the share of prompt text a worker could skip because it was already cached

With round-robin routing, LLMux and SGLang perform the same. The differences are within run-to-run noise, and neither run had errors. Single run each.

<sub>\* *Turn 1 is excluded: a chat's first message has nothing to reuse, whatever the routing.*</sub>

## Features

### Routing
- **OpenAI-compatible endpoint** (`POST /v1/chat/completions`)
  - Any OpenAI client works by changing one URL
  - Streamed and non-streamed replies; streams are relayed chunk by chunk, so the router adds no wait before the first token
- **Cache-aware routing** 
  - In progress
- **Cache-state tracking** 
  - In progress
- **Load-aware knob** 
  - In progress
- **Pluggable policies**
  - In progress

### Request Flow

```mermaid
flowchart LR
    C["Client"]

    subgraph R["LLMux router"]
        P["Routing policy"]
    end

    subgraph W["Workers (llama-server)"]
        W1["Worker 1<br/>slots + KV cache"]
        W2["Worker 2<br/>slots + KV cache"]
        WN["Worker N<br/>slots + KV cache"]
    end

    C -->|"1. chat request"| P
    P -->|"2–3. pick worker, forward"| W2
    P ~~~ W1
    P ~~~ WN
    W2 -.->|"4. streamed reply"| P
    P -.->|"reply + x-forwarded-to"| C
```

1. The client sends the whole conversation so far to `POST /v1/chat/completions`
2. The policy picks a worker, once per request
3. The router forwards the request unchanged
4. The worker streams its reply back as Server-Sent Events (`data: {...}` lines, ending in `data: [DONE]`); the router passes each chunk on as it arrives and adds an `x-forwarded-to` header naming the worker

### Reliability
- **Clear failures**
  - In progress
- **Health checks**
  - In progress

### Measurement
- **Traffic generator** (`loadgen/traffic.py`)
  - Seeded multi-turn chats, so every run sends identical traffic
  - Configurable number of chats, turns, and concurrency
- **Per-request CSV log**
  - TTFT, total time, prompt tokens reused from cache, serving worker, and any error

## Run it Yourself

*Results will vary somewhat between machines: speed depends on the CPU, the GPU, and how much memory they share.*

### Requirements
- macOS or Linux (on Windows, use [WSL](https://learn.microsoft.com/en-us/windows/wsl/install))
- Python 3.10+
- [llama.cpp](https://github.com/ggml-org/llama.cpp#quick-start) (on macOS: `brew install llama.cpp`); it uses your GPU automatically if one is supported
- About 6 GB of free memory for 4 workers

Tips:
- Use `127.0.0.1`, not `localhost`: on some machines `localhost` reaches a different server over IPv6
- For steady numbers, close other apps and plug in if you're on a laptop

### 1. Install
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install httpx fastapi uvicorn sglang-router
```

### 2. Start the workers
```bash
mkdir -p logs/slots results
for p in 8100 8101 8102 8103; do
  nohup llama-server -hf bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M --port $p -np 2 -c 8192 \
    --slot-save-path logs/slots --cache-ram 0 > logs/worker_$p.log 2>&1 &
done
```
- `-np 2`: 2 slots per worker
- `--cache-ram 0`: a worker only remembers what's in its slots (no backup copy in RAM)
- The first start downloads the model (~0.8 GB)

Check that all 4 are up (each prints `{"status":"ok"}`):
```bash
for p in 8100 8101 8102 8103; do curl -s 127.0.0.1:$p/health; echo; done
```

### 3. Start the router
```bash
python -m router.server --policy round_robin --workers \
  http://127.0.0.1:8100 http://127.0.0.1:8101 http://127.0.0.1:8102 http://127.0.0.1:8103
```

<details>
<summary>Compare with SGLang's router</summary>

```bash
python -m sglang_router.launch_router --policy round_robin --host 127.0.0.1 --port 8200 \
  --worker-urls http://127.0.0.1:8100 http://127.0.0.1:8101 http://127.0.0.1:8102 \
  http://127.0.0.1:8103
```
Use `--policy cache_aware` for its cache-aware mode, and point the benchmark at port 8200.
</details>

### 4. Run the benchmark
Clear every worker's cache, so each run starts cold:
```bash
for p in 8100 8101 8102 8103; do for s in 0 1; do
  curl -s -X POST "127.0.0.1:$p/slots/$s?action=erase"; echo
done; done
```

Then run 16 five-turn chats, 8 at a time:
```bash
python loadgen/traffic.py --url http://127.0.0.1:8300 --chats 16 --turns 5 --concurrency 8 \
  --seed 0 --label llmux_rr --out results/llmux_rr.csv
```
Each row of the CSV is one turn: TTFT, total time, tokens reused, worker, and any error.
