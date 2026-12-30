# Results

This file describes how numbers in the [README](../README.md#results) were measured. For the hardware and setup context, see the README.

## Workload

- One **run** = one pass of `loadgen/traffic.py`, which simulates 16 users each having a 5-message conversation (80 requests total)
  - 8 conversations run at once: when one finishes, the next starts
  - Within a conversation, each message is sent as soon as the previous reply arrives (no pauses)
- Every chat starts with the same system prompt: an instruction to count the nouns, verbs, adjectives and adverbs in a list of words
  - Each user message is a list of 150–250 random words
  - Every turn resends the whole chat so far, so a chat's prompt grows with each turn
- Every run uses the same seed, so every router gets the same messages
- All worker caches are cleared before each run
- Single run per router, no errors

## Table

<div align="center">

| Router | p50 TTFT\* | p90 TTFT\* | Prompt reused\* | Whole run |
|:---:|:---:|:---:|:---:|:---:|
| SGLang router (round-robin) | 1.64 s | 4.57 s | 34.7% | 40.1 s |
| LLMux router (round-robin) | 1.73 s | 3.42 s | 28.1% | 43.2 s |
| SGLang router (cache-aware) | **0.53 s** | 5.75 s | 60.0% | 30.9 s |
| LLMux router (cache-aware) | 0.61 s | **1.83 s** | **65.6%** | **27.7 s** |

</div>

<sub>\* *Turn 1 is excluded: a chat's first message has nothing to reuse, whatever the routing.*</sub>

## Definitions

- **TTFT** (time to first token): how long until the reply starts appearing

- **Prompt reused:** the share of prompt text a worker could skip because it was already cached
  - Calculated as (reused prompt tokens ÷ all prompt tokens) across all chats

- **Whole run:** time from the first request sent until the last reply finished

## vLLM's cache threshold

The benchmark runs vLLM's router with a setting changed from its default: `--cache-threshold 0.5` instead of 0.3.

The threshold is how much of the prompt a cached match has to cover before the router sends the request to the worker that has it. Below the threshold, the request is placed as if it were a new chat (using round-robin).

Same workload as above, single run each:

<div align="center">

| Threshold | p50 TTFT | p90 TTFT | Prompt reused | Whole run | Requests per worker |
|:---:|:---:|:---:|:---:|:---:|:---:|
| 0.3 (default) | 4.32 s | 6.17 s | 15.1% | 49.6 s | 80 / 0 / 0 / 0 |
| 0.5 | 0.62 s | 1.29 s | 75.4% | 22.7 s | 20 / 20 / 20 / 20 |

</div>

At 0.3, every request went to one worker. Every chat starts with the same system prompt, and on a chat's first message that system prompt is more than 30% of the prompt. So each new chat matched the worker that had already seen the system prompt, while the other three workers sat idle.

At 0.5, a first message's match (the system prompt alone) falls below the bar, so new chats are spread across the workers. Later messages in a chat share far more than half their prompt with the previous turn, so they still follow their chat to the same worker. 

Ultimately, the default of 0.3 doesn't fit a workload where every chat starts with the same system prompt. At 0.5, vLLM's router spreads chats evenly like LLMux does, so the comparison isn't skewed by one overloaded worker.
