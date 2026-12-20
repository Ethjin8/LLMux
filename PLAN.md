# LLMux: cache-aware inference router for LLMs

## Overview

### Problem

- LLMs do expensive work before they start answering: they process the whole prompt and store the intermediate results in a **KV cache**
  - *KV cache* = the stored keys and values for every token so far, so the model can compare each new word against them without recomputing them
- Many real prompts start with the same long text (e.g., shared system prompt) → a server that has already processed that text can reuse its cache and skip most of the work
- Standard load balancers ignore this → round-robin routing scatters related requests across servers, so the same text gets reprocessed over and over

### Solution

- LLMux is a load balancer that sits in front of several copies of a large language model and decides which copy should handle each request
  - From-scratch version of the model-gateway layer found in production serving systems like SGLang and vLLM
- Routes each request to the server most likely to already have its opening text cached, while making sure no single server gets overloaded
- **Goal:** lower time to first token (TTFT), meaning less wait before the reply starts, and more throughput from the same hardware

## Features

### Routing

- **Pluggable routing policies**, each benchmarked against the others
  - Round-robin (baseline)
  - Prefix-tree (radix tree) matching to find the server with the longest shared opening text
  - *Later addition* → consistent hashing on the prompt prefix
- **Load-aware routing:** a tunable setting that balances cache reuse against queue length, so a popular prompt doesn't swamp one server
- **Cache-state tracking:** the router estimates what each worker has cached from its own past routing decisions, with entries expiring over time
- **OpenAI-compatible API:** any tool that works with OpenAI (chat UIs, coding assistants, scripts) can point at LLMux by changing one URL

### Reliability

- **Health checks:** detects dead or unresponsive workers within seconds and routes around them
- **Cache warm-up on failover** *(stretch)*: saves hot KV caches to disk and restores them onto replacement workers, so users don't feel a cold start

### Measurement

- **Realistic traffic generator**
  - *Primary* → multi-turn chats
  - *Later additions* → shared system prompts, RAG-style queries where some documents are far more popular than others
- **Results storage:** per-request CSV log plus charts of TTFT (median and 99th percentile), cache hit rate, per-worker load, and throughput
- **Fault injection:** kill workers mid-load-test and measure recovery time and the drop in cache hit rate
- **Benchmarks** against round-robin and against SGLang's router, with an honest write-up of the differences
- **Fleet simulator** *(stretch)*: tests routing policies at 64+ fake workers, using timing measured from real workers
  - Fake workers expose the same API endpoints
  - Contain a fake KV cache (keeps a list of which prompt chunks it's already "processed")
  - Based on real workers, produce tokens (prefill, decode, queueing) with appropriate wait times
  - Fake reply is given

## Tech Stack

| Area | Technology |
|---|---|
| Model workers | llama.cpp (`llama-server`) running a small quantized model (~0.5–1B parameters) on Apple Silicon |
| Router | Python (asyncio + FastAPI); optional Go rewrite of the hot path for performance |
| Routing data structures | Radix tree (prefix tree); consistent-hash ring *(later)* |
| Testing and measurement | Traffic generation via Python scripts / Locust |
| Observability | Per-request CSV logs analyzed with pandas + matplotlib *(Prometheus + Grafana later)* |
| Simulator *(stretch)* | Python simulation calibrated against measured worker timings |
| Infrastructure | Cache persistence via `llama-server` slot save/restore to local disk *(stretch)*; shell scripts for orchestration; single Mac laptop (16 GB+ RAM) |

## Impact

### Learning

- Turns core system-design concepts (load balancing, caching, consistent hashing, fault tolerance, ML infra) into things built and measured

### Real Use Cases

- Small shared AI setups, self-hosted llama.cpp groups, and policy testing

### Limitations

- Mainly a portfolio project; not replacing production routers like SGLang or vLLM for large GPU fleets

## Timeline

### Week 1: Setup, benchmarks, and baseline router

- **Day 1:** Get `llama-server` running with a small model (Llama 3.2 1B Instruct, Q4)
  - Run 3–4 workers on different ports → send the same long prompt twice by hand and watch the second one start faster
  - Record rough timings for cache hits vs. misses (useful later for the simulator)
  - Run the hit/miss experiment on a single-slot worker (`-np 1`), checking which timing fields (`prompt_n`, `cache_n`) the responses return
- **Day 2:** Build the multi-turn chat traffic generator, recording TTFT for every request
  - Install SGLang's router, point it at your workers, and run it in round-robin mode and cache-aware mode → those are your baseline and target numbers
  - Give all test chats the same short system prompt (needed for Day 8's hot-spot experiments)
  - **Timebox this:** if SGLang won't cooperate with `llama-server` by end of day, write down what broke and move on (the fallback is reimplementing its policy inside LLMux later)
- **Days 3–4:** The bare-bones LLMux router
  - An OpenAI-compatible endpoint that sends requests round-robin and streams replies back
  - Router labels each response with the worker it chose, so the CSV can show per-worker load
  - Check that its numbers roughly match SGLang's round-robin
- **Day 5:** Analysis script that converts CSV data to charts (e.g., matplotlib)
  - Make the first baseline charts for round-robin vs. SGLang

**End of week:** you know the number to beat, LLMux handles real traffic, and you have your first baseline charts.

### Week 2: Smart routing, failure handling, and results

- **Days 6–7:** Prefix-tree (radix tree) matching and cache-state tracking with expiry
  - Rerun the load test and make the first before-and-after chart
- **Day 8:** The load-aware knob that trades cache hits against queue length
  - Run hot-spot experiments and pick where to set it
  - This is the feature people will judge the project by, so if anything slips, protect this day
- **Day 9:** Health checks, automatic rerouting, and removing dead workers from the tree
  - Kill workers mid-test and measure detection time, recovery time, and the drop in cache hit rate
- **Day 10:** Final benchmark of LLMux vs. round-robin vs. SGLang's cache-aware router
  - Write the README with results, charts, and the tradeoffs you hit

**End of week:** core features done, with numbers to back them up.

### After the core

- Consistent hashing on the prompt prefix
- Shared system prompts and RAG-style queries in the traffic generator
- Cache warm-up on failover
- Fleet simulator with fake workers (64+)
- Go rewrite of the router's hot path
- Integrate Prometheus + Grafana for nicer, industry-standard data visualizations
- Running it for real users (labmates or a club) and reporting the results
- Upstream contribution to SGLang's or vLLM's router
