import argparse
import asyncio
import csv
import json
import random
import time

import httpx

# Response header in which the LLMux router names the worker it picked (see router/server.py)
WORKER_HEADER = "x-llmux-worker"

SYSTEM_PROMPT = (
    "You are a careful language assistant. The user will send you a list of English words. "
    "Count how many of the words are nouns, verbs, adjectives, and adverbs. "
    "If a word can belong to more than one category, choose the most common usage. "
    "Answer in one short line using the format: nouns=N, verbs=N, adjectives=N, adverbs=N. "
    "Do not explain your reasoning, do not repeat the words, and do not add any other text. "
    "If the user sends a follow-up list, count only the new list and use the same format."
)

WORD_POOL = [
    # nouns (13)
    "river", "phone", "table", "awe", "anguish", "fear", "religion",
    "prophet", "holiday", "intern", "war", "napkin", "hero",
    # verbs (13)
    "build", "ran", "shot", "played", "tried", "marvel", "jumped",
    "wrote", "carried", "opened", "sang", "threw", "laughed",
    # adjectives (13)
    "interesting", "determined", "final", "frothing", "celebratory", "alien", "quiet",
    "bright", "heavy", "ancient", "gentle", "bitter", "narrow",
    # adverbs (13)
    "slowly", "quickly", "softly", "rarely", "gladly", "boldly", "often",
    "never", "loudly", "nearly", "calmly", "barely", "eagerly",
]


def build_chats(chat_count, turn_count, seed):
    """Build user messages randomly from a pool of words"""

    rng = random.Random(seed)

    chats = []

    for _ in range(chat_count):
        user_messages = []

        for _ in range(turn_count):
            count = rng.randint(150, 250)
            words = rng.choices(WORD_POOL, k=count)
            message = " ".join(words)
            user_messages.append(message)

        chats.append(user_messages)

    return chats


async def send_turn(client, url, messages):
    """Send one chat turn to a worker, stream the reply, and time it.

    Returns (reply, ttft_ms, total_ms, timings, worker).
    """
    # Request body (OpenAI chat format)
    request = {
        "messages": messages,
        "max_tokens": 50,
        "temperature": 0,                           # same input -> same reply every run
        "stream": True,                             # get the reply in pieces, so TTFT is measurable
        "stream_options": {"include_usage": True},  # ask for a final chunk with usage + timings
    }

    reply_pieces = []  # streamed reply text, one piece per chunk
    total_ms = None    # full request time (ms)
    ttft_ms = None     # time to first token (ms); stays None if no text arrives
    timings = {}       # llama-server's report (cache_n, prompt_n, ...), from the final chunk

    start = time.perf_counter()

    # Open a streamed POST to the chat endpoint
    async with client.stream("POST", f"{url}/v1/chat/completions", json=request) as response:
        # Headers arrive before the body, so the worker label is readable right away
        worker = response.headers.get(WORKER_HEADER)
        response.raise_for_status()
        async for line in response.aiter_lines():
            # SSE layer: skip blank separators, strip the "data: " envelope
            if not line:
                continue
            payload = line.removeprefix("data: ")

            # OpenAI's defined end-of-stream marker (not JSON, so check before parsing)
            if payload.startswith("[DONE]"):
                break
            else:
                payload = json.loads(payload)       # convert payload string to JSON
                choices = payload.get("choices")

                # Text piece: skips role/finish chunks (no content) and the usage chunk (empty choices)
                if choices:
                    text = choices[0].get("delta", {}).get("content")
                    if text:
                        reply_pieces.append(text)
                        if ttft_ms is None:
                            ttft_ms = 1000 * (time.perf_counter() - start)

                # llama-server timings, sent in the final usage chunk
                if payload.get("timings"):
                    timings = payload.get("timings")

    total_ms = 1000 * (time.perf_counter() - start)
    reply = "".join(reply_pieces)

    return reply, ttft_ms, total_ms, timings, worker


async def run_chat(client, url, semaphore, chat_id, user_messages, think_time, label, run_start, report_progress):
    """
    Play one chat turn by turn (user messages fixed beforehand).

    Returns one CSV row (dict) per turn attempted.
    """
    rows = []
    rng = random.Random(chat_id)    # seeded per chat, so its pauses are the same in every run

    # The conversation so far, in OpenAI message format
    history = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Wait for one of the shared seats (only --concurrency chats run at once).
    # The whole chat holds its seat, including the pauses between its turns.
    async with semaphore:
        for turn, user_text in enumerate(user_messages, start=1):
            # Random pause to simulate the user reading and typing
            if turn > 1:
                await asyncio.sleep(rng.uniform(0, think_time))

            history.append({"role": "user", "content": user_text})

            # When this turn began, in seconds since the run started
            start_time = time.perf_counter() - run_start

            try:
                reply, ttft_ms, total_ms, timings, worker = await send_turn(client, url, history)

                # Put the model's reply back into the history, so the next turn's
                # prompt starts with everything up to now (the cacheable prefix)
                history.append({"role": "assistant", "content": reply})

                cache_n = timings.get("cache_n")    # prompt tokens reused from cache
                prompt_n = timings.get("prompt_n")  # prompt tokens actually processed
                if cache_n is not None and prompt_n is not None:
                    prompt_tokens = cache_n + prompt_n
                else:
                    prompt_tokens = None

                rows.append({
                    "label": label,
                    "chat_id": chat_id,
                    "turn": turn,
                    "start_time": start_time,
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                    "prompt_tokens": prompt_tokens,
                    "cache_n": cache_n,
                    "prompt_n": prompt_n,
                    "worker": worker,
                    "error": None,
                })

            except Exception as e:
                # Any failure (worker down, timeout, 5xx, bad chunk): record it, don't crash the run.
                # Measurements are None (empty CSV cells), not 0, so they don't skew averages.
                if isinstance(e, httpx.HTTPStatusError):
                    worker = e.response.headers.get(WORKER_HEADER)      # an error status still came with headers, so worker is known
                else:
                    worker = None       # other failures (couldn't connect, broken stream) have no response to read

                rows.append({
                    "label": label,
                    "chat_id": chat_id,
                    "turn": turn,
                    "start_time": start_time,
                    "ttft_ms": None,
                    "total_ms": None,
                    "prompt_tokens": None,
                    "cache_n": None,
                    "prompt_n": None,
                    "worker": worker,
                    "error": repr(e),
                })
                break
            finally:
                report_progress()

    return rows


async def run_all(args, chats):
    semaphore = asyncio.Semaphore(args.concurrency)
    run_start = time.perf_counter()
    total = sum(len(user_messages) for user_messages in chats)
    progress_interval = max(1, args.turns)
    completed = 0

    def report_progress():
        nonlocal completed
        completed += 1
        if completed % progress_interval == 0:
            print(f"{completed}/{total}", flush=True)

    async with httpx.AsyncClient(timeout=120) as client:
        calls = [
            run_chat(client, args.url, semaphore, chat_id, user_messages, args.think_time, args.label, run_start, report_progress)
            for chat_id, user_messages in enumerate(chats)
        ]
        results = await asyncio.gather(*calls)

    rows = []
    for chat_rows in results:
        rows.extend(chat_rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description="Multi-turn chat load generator for LLMux")

    parser.add_argument("--url", type=str, required=True, help="Worker or router base URL, e.g. http://127.0.0.1:8100")
    parser.add_argument("--chats", type=int, default=16, help="Total number of chats in the run")
    parser.add_argument("--turns", type=int, default=5, help="Number of turns per chat")
    parser.add_argument("--concurrency", type=int, default=8, help="Most chats that can be in progress at once")
    parser.add_argument("--seed", type=int, default=0, help="Seed chats with constant to ensure identical runs")
    parser.add_argument("--think-time", type=float, default=0.0, help="Longest pause before each later turn, in seconds (random, 0 = no pauses)")
    parser.add_argument("--label", type=str, required=True, help="Name of setup being run, written into every row")
    parser.add_argument("--out", type=str, required=True, help="Output CSV path, e.g. results/day2_rr.csv")

    args = parser.parse_args()

    chats = build_chats(args.chats, args.turns, args.seed)

    rows = asyncio.run(run_all(args, chats))

    fieldnames = [
        "label", "chat_id", "turn", "start_time", "ttft_ms",
        "total_ms", "prompt_tokens", "cache_n", "prompt_n", "worker", "error",
    ]
    with open(args.out, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    errors = sum(1 for row in rows if row["error"] is not None)
    print(f"{len(rows)} rows, {errors} errors -> {args.out}")


if __name__ == "__main__":
    main()
