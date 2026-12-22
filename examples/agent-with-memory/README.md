# An agent with memory, tested by MemCanary

[`agent.py`](agent.py) is a small rule-based agent whose users share one SQLite memory, plus the adapter that
lets MemCanary test it. Use it as a starting point for your own agent.

```sh
cd examples/agent-with-memory
python agent.py                                                              # see the leak in a chat
memcanary run --adapter agent:AgentAdapter --config leaky.yaml               # fails
memcanary run --adapter agent:AgentAdapter --config governed.yaml            # passes
pytest --leakage --leakage-adapter agent:AgentAdapter --leakage-config governed.yaml
```

[`workflow.example.yml`](workflow.example.yml) does the same in GitHub Actions. It refers to the tag `v0`, which
does not exist until the first release.
