<h1 align="center">LLMux</h1>

<p align="center">
  A KV-cache-aware inference router for LLMs that routes requests by prompt-prefix overlap to cut
  response time, inspired by production systems like <a href="https://github.com/sgl-project/sglang">SGLang</a>.
</p>

## Overview
LLMs don't remember conversations. Every time you send a message, the chat app sends the entire conversation so far, and the model reads all of it again before it starts replying. 

To skip the rereading, each **worker** (one running copy of the model) keeps a **KV cache**: the model's saved work on text it has already read. But each worker only has its own cache, and typical load balancers ignore this, sending messages to workers that have never seen the conversation.

LLMux is a **load balancer** that knows what each worker has cached. It tracks which conversations each worker has recently read and sends every request to the worker that already holds the longest matching start of its prompt. If that worker is overloaded, LLMux trades some cache reuse for a shorter queue. The result is faster replies from the same hardware.

## Features

### Key Definitions

- **Worker:** one [llama.cpp](https://github.com/ggml-org/llama.cpp) `llama-server` process (several can run on one machine)
- **Slot:** space inside a worker for one conversation, with its own KV cache

### Routing
- **OpenAI-compatible endpoint** (`POST /v1/chat/completions`)
  - Any OpenAI client works by changing one URL
  - Replies can be streamed in chunks or non-streamed (`traffic.py` requests stream automatically)
- **Cache-aware routing**
  - Uses radix tree to find the worker that was already sent the longest matching start of the prompt
  - Follows the match only if it covers at least 40% of the prompt, so a shared system prompt alone doesn't pull every chat to one worker
  - Anything below 40% counts as a new chat and is assigned based on round-robin routing
- **Cache-state tracking**
  - Estimates what each worker has cached from the router's own past decisions, without querying the workers
  - Forgets entries that haven't been used for 5 minutes (configurable by user)
- **Load-aware knob** 
  - In progress
- **Pluggable policies**
  - `round_robin` and `cache_aware`, chosen with `--policy`

### Request Flow

<p align="center">
  <img src="docs/request-flow.png" alt="Request flow: client to LLMux router to workers and back" width="800">
</p>

1. The client sends the whole conversation so far to `POST /v1/chat/completions`
2. The policy picks a worker, once per request
3. The router forwards the request unchanged
4. The worker streams its reply back as Server-Sent Events (`data: {...}` lines, ending in `data: [DONE]`)
5. The router passes each chunk on as it arrives and adds an `x-llmux-worker` header naming the worker

### Reliability
- **Clear failures**
  - In progress
- **Health checks**
  - In progress

### Measurement
- **Traffic generator** (`loadgen/traffic.py`)
  - Seeded multi-turn chats, so every run sends identical traffic
  - Configurable number of chats, turns, and concurrency
  - Optional random pauses between turns, to simulate the user reading and typing
- **Benchmark scripts**
  - Works with LLMux, SGLang's router, and vLLM's router
  - All three get the same traffic and the same workers
- **Per-request CSV log**
  - TTFT, total time, prompt tokens reused from cache, serving worker, and any error

## Results

**Setup**
- One MacBook (Apple M4, 16 GB)
- 4 workers × 2 slots, Llama 3.2 1B Instruct (4-bit)
- Both routers send requests to the same llama.cpp workers: only SGLang's router (`sglang-router`) is used, not its inference engine
- All workers share one GPU → absolute times are machine-specific, comparisons hold between routers

**Workload**
- One **run** = one pass of `traffic.py`, which simulates 16 users each having a 5-message conversation (80 requests total)
  - 8 conversations run at once—when one finishes, the next starts
  - Within a conversation, each message is sent as soon as the previous reply arrives (no pauses)
- All caches cleared before each run

<div align="center">

| Router | p50 TTFT\* | p90 TTFT\* | Prompt reused\* | Whole run |
|:---:|:---:|:---:|:---:|:---:|
| SGLang router (round-robin) | 1.64 s | 4.57 s | 34.7% | 40.1 s |
| LLMux router (round-robin) | 1.73 s | 3.42 s | 28.1% | 43.2 s |
| SGLang router (cache-aware) | **0.53 s** | 5.75 s | 60.0% | 30.9 s |
| LLMux router (cache-aware) | 0.61 s | **1.83 s** | **65.6%** | **27.7 s** |

</div>

- **TTFT** (time to first token): how long until the reply starts appearing
- **Prompt reused:** the share of prompt text a worker could skip because it was already cached
  - Calculated as (reused prompt tokens ÷ all prompt tokens) across all chats

With round-robin routing, LLMux and SGLang's router perform the same. The differences are within run-to-run noise.

LLMux's cache-aware routing cuts p50 TTFT by about 65% compared with its own round-robin.

Single run each, no errors.

<sub>\* *Turn 1 is excluded: a chat's first message has nothing to reuse, whatever the routing.*</sub>

## Run it Yourself

*Results will vary somewhat between machines: speed depends on the CPU, the GPU, and how much memory they share.*

### Requirements
- macOS or Linux (on Windows, use [WSL](https://learn.microsoft.com/en-us/windows/wsl/install))
- Python 3.10+
- [llama.cpp](https://github.com/ggml-org/llama.cpp#quick-start) (on macOS: `brew install llama.cpp`)
- About 6 GB of free memory for 4 workers
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (only for benchmarking vLLM's router)

Tips:
- Use `127.0.0.1`, not `localhost`: on some machines `localhost` reaches a different server over IPv6
- For steady numbers, close other apps and plug in if you're on a laptop

Run every command from the repo root (the `LLMux` folder).

### 1. Install
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
To benchmark vLLM's router too, open Docker Desktop and build its image:
```bash
docker build -t llmux-vllm-router benchmarking/vllm
```

### 2. Start the workers
```bash
./benchmarking/workers.sh
```
The script waits until all 4 workers have loaded (the first run also downloads the model, ~0.8 GB). They're ready when you see:
```
Worker 8100: ok
Worker 8101: ok
Worker 8102: ok
Worker 8103: ok
```
If a worker quits or isn't ready within 5 minutes, you'll see an error naming its log file. Fix the problem, then run the script again (only missing workers will be started).

### 3. Run a benchmark
Run the command for the router you want to test:

| Router | Command | Policies |
|---|---|---|
| LLMux | `./benchmarking/run.sh llmux cache_aware` | `round_robin`, `cache_aware` |
| SGLang | `./benchmarking/run.sh sglang cache_aware` | `round_robin`, `cache_aware` |
| vLLM | `./benchmarking/vllm/run.sh cache_aware 0.5` | `round_robin`, `cache_aware` |

The script clears every worker's cache, starts the router, sends 16 five-turn chats through it (8 at a time), then stops the router. It's done when you see:
```
80 rows, 0 errors -> results/llmux_cache_aware.csv
Finished llmux cache_aware benchmark
```
The workers keep running, so you can run more benchmarks right away. When you're finished, stop them:
```bash
./benchmarking/stop_workers.sh
```

#### Pauses between turns
By default, each chat sends its next message the moment it gets a reply. To add a random pause of up to 6 seconds before each one:
```bash
THINK_TIME=6 ./benchmarking/run.sh llmux cache_aware
```
Only compare runs that used the same setting.

#### Why vLLM has its own script
vLLM's router only ships for Linux, so it runs in Docker (only tested with Docker Desktop on macOS). It also needs an adapter for each worker (`benchmarking/vllm/adapter.py`), because it compares token IDs and asks the workers for them through an endpoint `llama-server` doesn't have. The script starts and stops the container and the adapters. Everything else works the same as for the other two.

The `0.5` is how much of a prompt has to match before the router follows it. The default is 0.3, but the shared system prompt is already more than that, so all 80 requests end up on one worker.

### 4. Read the results
Each benchmark saves its results to `results/<router>_<policy>.csv` (vLLM runs with a threshold add it to the name, e.g. `vllm_cache_aware_0.5.csv`). Running the same one again overwrites its file, so rename it first if you want to keep it.

Each row is one turn of one chat:

| Column | Meaning |
|---|---|
| `label` | Router and policy being tested, e.g. `llmux_round_robin` |
| `chat_id` | Which chat the turn belongs to (0–15) |
| `turn` | Position in the chat (1–5) |
| `start_time` | When the turn was sent, in seconds since the run began |
| `ttft_ms` | Time to first token, in milliseconds |
| `total_ms` | Time until the full reply arrived, in milliseconds |
| `prompt_tokens` | Prompt length in tokens (`cache_n` + `prompt_n`) |
| `cache_n` | Prompt tokens reused from the worker's cache |
| `prompt_n` | Prompt tokens the worker had to process |
| `worker` | Address of the worker that served the turn (empty for SGLang's router) |
| `error` | What went wrong (empty if the turn succeeded) |

Better routing shows up as a higher `cache_n` and a lower `ttft_ms`.

### Use LLMux without the benchmark
With the workers running, start the router:
```bash
python -m router.server --policy cache_aware --port 8300 --workers \
  http://127.0.0.1:8100 http://127.0.0.1:8101 http://127.0.0.1:8102 http://127.0.0.1:8103
```
Then point any OpenAI-compatible app at `http://127.0.0.1:8300/v1`. Stop the router (Ctrl+C) before running a benchmark, which needs the same port.
