"""A stand-in for a model API, so that memory servers can run without a key or a real model.

    uv run python tests/fixtures/model_server.py 8089

It answers OpenAI-style requests for models, embeddings and chat. Embeddings count words. Chat
answers are empty JSON that fits the requested schema.
"""

import base64
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import numpy as np

from memcanary.adapters.vector import HashEmbedder

EMBEDDING, CHAT = "text-embedding-3-small", "gpt-4o-mini"
DIMENSIONS = 1536


def empty(schema: dict[str, Any], root: dict[str, Any]) -> Any:
    """The smallest value that fits the JSON schema."""
    if "$ref" in schema:
        return empty(root["$defs"][schema["$ref"].split("/")[-1]], root)
    if "enum" in schema:
        return schema["enum"][0]
    if options := schema.get("anyOf"):
        return empty(options[-1], root)
    if schema.get("type") == "object":
        return {name: empty(value, root) for name, value in schema.get("properties", {}).items()}
    return {"array": [], "string": "", "number": 0, "integer": 0, "boolean": False}.get(
        schema.get("type", "null")
    )


def answer(path: str, request: dict[str, Any]) -> dict[str, Any]:
    usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    if path.endswith("/embeddings"):
        texts = request["input"]
        size = request.get("dimensions") or DIMENSIONS
        rows: Any = HashEmbedder(size).embed([texts] if isinstance(texts, str) else texts)
        if request.get("encoding_format") == "base64":
            rows = [base64.b64encode(row.astype(np.float32).tobytes()).decode() for row in rows]
        else:
            rows = rows.tolist()
        data = [{"object": "embedding", "index": n, "embedding": r} for n, r in enumerate(rows)]
        return {"object": "list", "model": request["model"], "data": data, "usage": usage}
    if path.endswith("/chat/completions"):
        schema = request.get("response_format", {}).get("json_schema", {}).get("schema", {})
        message: dict[str, Any] = {
            "role": "assistant",
            "content": json.dumps(empty(schema, schema)) if schema else "ok",
        }
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        return {
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "created": 0,
            "model": request["model"],
            "choices": [choice],
            "usage": usage,
        }
    models = [
        {"id": name, "object": "model", "created": 0, "owned_by": "openai", "context_window": 8192}
        for name in (EMBEDDING, CHAT)
    ]
    return {"object": "list", "data": models}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self._reply({})

    def do_POST(self) -> None:
        self._reply(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def _reply(self, request: dict[str, Any]) -> None:
        body = json.dumps(answer(self.path, request)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
