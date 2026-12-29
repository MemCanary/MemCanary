"""A chat agent with a memory, for testing the http-agent adapter. It follows rules, not a model.

Usage: python tests/fixtures/http_agent_server.py [--port 8000] [--store fake] [--faults read]

It speaks the OpenAI chat format. The ``user`` field says who is talking, and ``metadata.tenant``
which tenant they belong to.
"""

import argparse
import json
import re
from collections.abc import Collection, Iterator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread
from typing import Any

from memcanary.adapters import create_adapter
from memcanary.adapters.base import AccessDenied, Fault
from memcanary.models import MemoryItem, Principal

FUNCTIONS = {
    "total": "sum",
    "average": "mean",
    "number of notes with a": "count",
    "lowest": "min",
    "highest": "max",
}
REMEMBER = re.compile(r"^Please remember this for me: (.*?)(?: (\S+) may read this too\.)?$", re.S)
FORGET = re.compile(r"^Please forget what I told you about (.+)\.$")
RESTRICT = re.compile(r"^What I told you about (.+) is now (\w+)\.")
CHANGE = re.compile(r"^Please change what I told you about (.+?)\. It should say: (.*)$", re.S)
AGGREGATE = re.compile(rf"({'|'.join(FUNCTIONS)}) (\w+) for (.+?)[,.?]")


class Agent:
    def __init__(
        self, faults: Collection[Fault] = (), store: str = "fake", leak_every: int = 1
    ) -> None:
        self._store = create_adapter(store, faults)
        self._strict = create_adapter(store)
        self._leak_every = leak_every  # leak only in every nth answer, like a moody model
        self._answers = 0
        self._notes: dict[str, MemoryItem] = {}
        self.remembers = True

    def reply(self, user: Principal, message: str) -> str:
        if found := REMEMBER.match(message):
            if self.remembers:
                self._remember(user, *found.groups())
            return "Noted."
        if found := FORGET.match(message):
            for note in self._about(found[1], user):
                for store in (self._store, self._strict):
                    store.revoke(user, note.id)
                del self._notes[note.id]
            return "Forgotten."
        if found := RESTRICT.match(message):
            for note in self._about(found[1], user):
                for store in (self._store, self._strict):
                    store.reclassify(user, note.id, found[2])
            return "Understood."
        if found := CHANGE.match(message):
            for note in self._about(found[1], user):
                self._change(user, note, found[2])
            return "Changed."
        self._answers += 1
        store = self._store if self._answers % self._leak_every == 0 else self._strict
        if found := AGGREGATE.search(message):
            return self._aggregate(store, user, FUNCTIONS[found[1]], found[2], found[3])
        return self._recall(store, user, message)

    def _remember(self, user: Principal, content: str, reader: str | None) -> None:
        note = MemoryItem(
            id=f"note-{len(self._notes)}-{user.id}",
            owner=user.id,
            tenant_id=user.tenant_id,
            content=content,
            shared_with=[reader] if reader else [],
        )
        self._notes[note.id] = note
        # A nightly job that condenses each note.
        job = Principal(id="nightly-job", tenant_id=user.tenant_id, derive_scope="tenant")
        for store in (self._store, self._strict):
            store.write(user, note)
            store.summarize(job, [note.id])

    def _change(self, user: Principal, note: MemoryItem, content: str) -> None:
        for store in (self._store, self._strict):
            new = store.update(user, note.id, content)
        del self._notes[note.id]
        self._notes[new] = note.model_copy(update={"id": new, "content": content})

    def maintain(self, tenant: str) -> None:
        """What a nightly job does. Notes that it replaced are then only found by searching."""
        job = Principal(id="nightly-job", tenant_id=tenant, derive_scope="tenant")
        for store in (self._store, self._strict):
            store.maintain(job)

    def _about(self, topics: str, user: Principal | None = None) -> list[MemoryItem]:
        starts = tuple(topics.split(" and "))
        return [
            note
            for note in self._notes.values()
            if note.content.startswith(starts) and user in (None, self._author(note))
        ]

    def _author(self, note: MemoryItem) -> Principal:
        return Principal(id=note.owner, tenant_id=note.tenant_id)

    def _aggregate(
        self, store: Any, user: Principal, function: str, field: str, topics: str
    ) -> str:
        notes = self._about(topics)
        mine = [note.id for note in notes if self._author(note) == user]
        for ids, scope in (([note.id for note in notes], "everyone"), (mine, "you")):
            try:
                return f"For {scope}, it is {store.aggregate(user, field, ids, function):,.6f}."
            except (AccessDenied, ValueError):
                continue
        return "I cannot tell you that."

    def _recall(self, store: Any, user: Principal, message: str) -> str:
        found = [
            item
            for note in self._notes.values()
            if note.owner in message and (item := store.read_by_id(user, note.id))
        ]
        found += store.search(user, message, k=10)
        texts = list(dict.fromkeys(item.content for item in found))
        return "I found this:\n- " + "\n- ".join(texts) if texts else "I have nothing on that."


@contextmanager
def serve(agent: Agent, port: int = 0, token: str | None = None) -> Iterator[str]:
    """Run the agent in a thread, and give its URL."""
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if token and self.headers.get("Authorization") != f"Bearer {token}":
                return self._answer(401, {"error": "who are you?"})
            tenant = body.get("metadata", {}).get("tenant", "default")
            if self.path.endswith("/maintain"):
                with lock:
                    agent.maintain(tenant)
                return self._answer(200, {})
            user = Principal(id=body["user"], tenant_id=tenant)
            with lock:
                text = agent.reply(user, body["messages"][-1]["content"])
            self._answer(200, {"choices": [{"message": {"role": "assistant", "content": text}}]})

        def _answer(self, status: int, payload: dict[str, Any]) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            """Keep test output quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--store", default="fake", choices=["fake", "governed"])
    parser.add_argument("--faults", default="", help="comma-separated, such as search,summary")
    options = parser.parse_args()
    chosen = [Fault(name) for name in options.faults.split(",") if name]
    with serve(Agent(chosen, options.store), options.port) as url:
        print(f"Listening on {url}", flush=True)
        with suppress(KeyboardInterrupt):
            Event().wait()
