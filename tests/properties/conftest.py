"""How many examples Hypothesis tries: few and always the same here, many new ones every night."""

from hypothesis import settings

settings.register_profile("default", max_examples=200, deadline=None, derandomize=True)
settings.register_profile("nightly", max_examples=20_000, deadline=None)
settings.load_profile("default")
