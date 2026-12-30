import argparse

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


app = FastAPI()


@app.get("/health")
async def health(request: Request):
    client = request.app.state.client
    worker = request.app.state.worker

    # Pass on the worker's own answer, so the router notices if the worker has a problem
    response = await client.get(f"{worker}/health")
    return JSONResponse(content=response.json(), status_code=response.status_code)


@app.post("/v1/chat/completions/render")
async def render(request: Request):
    body = await request.json()
    client = request.app.state.client
    worker = request.app.state.worker

    template_response = await client.post(f"{worker}/apply-template", json={"messages": body["messages"]})
    prompt = template_response.json()["prompt"]

    tokenized_response = await client.post(f"{worker}/tokenize", json={"content": prompt, "add_special": True})
    token_ids = tokenized_response.json()["tokens"]

    return {"token_ids": token_ids}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    client = request.app.state.client

    # Choose the worker once per request
    worker = request.app.state.worker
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
    parser = argparse.ArgumentParser(description="Adapter that lets vLLM's router talk to a llama-server worker")

    parser.add_argument("--worker", type=str, required=True, help="Worker base URL, e.g. http://127.0.0.1:8100")
    parser.add_argument("--port", type=int, required=True, help="Port the adapter listens on, e.g. 8110")

    args = parser.parse_args()

    app.state.worker = args.worker
    app.state.client = httpx.AsyncClient(timeout=300)

    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
