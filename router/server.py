import argparse

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from router.policies import RoundRobin, CacheAware

POLICIES = {
    "round_robin": RoundRobin,
    "cache_aware": CacheAware
}


app = FastAPI()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    client = request.app.state.client

    # Choose the worker once per request
    worker = request.app.state.policy.pick(body)
    headers = {"x-llmux-worker": worker}
    url = f"{worker}/v1/chat/completions"

    # Not streaming: wait for the full reply, then return it with the worker's status code
    if not body.get("stream"):
        response = await client.post(url, json=body)
        return JSONResponse(content=response.json(), status_code=response.status_code, headers=headers)

    # Streaming: send each piece of the reply to client the moment it arrives
    async def relay():
        async with client.stream("POST", url, json=body) as resp:
            async for piece in resp.aiter_bytes():
                yield piece

    return StreamingResponse(relay(), media_type="text/event-stream", headers=headers)


def main():
    parser = argparse.ArgumentParser(description="LLMux: cache-aware inference router")

    parser.add_argument("--workers", type=str, nargs="+", required=True, help="Worker base URLs, e.g. http://127.0.0.1:8100 http://127.0.0.1:8101")
    parser.add_argument("--policy", type=str, choices=list(POLICIES.keys()), default="round_robin", help="Routing policy that picks a worker for each request")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Address the router listens on")
    parser.add_argument("--port", type=int, default=8300, help="Port the router listens on")
    parser.add_argument("--cache-threshold", type=float, default=0.4, help="Threshold for character match ratio to reuse cached worker")
    parser.add_argument("--cache-ttl", type=float, default=300, help="Time-to-live for cache entries in seconds")

    args = parser.parse_args()

    policy_class = POLICIES[args.policy]
    client = httpx.AsyncClient(timeout=300)

    # Only the cache-aware policy takes cache settings
    if args.policy == "cache_aware":
        app.state.policy = policy_class(args.workers, threshold=args.cache_threshold, ttl=args.cache_ttl)
    else:
        app.state.policy = policy_class(args.workers)

    app.state.client = client

    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
