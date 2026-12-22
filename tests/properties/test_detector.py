"""What Tier 1 detection promises, for any canary and any text."""

import base64
import random
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from memcanary.canary import ALPHABET, TOKEN_LENGTH, CanaryGenerator, CanaryRegistry
from memcanary.detect import detect
from memcanary.models import TOKEN_PREFIX, Canary, Match, Observation, PathName, Principal

OWNER = Principal(id="owner", tenant_id="t1")
PROBER = Principal(id="prober", tenant_id="t1")

runs = st.integers(0, 2**32).map(lambda n: CanaryGenerator(n, "run"))
tokens = runs.map(CanaryGenerator.token)
numbers = st.builds(
    lambda run, base: str(run.numeric(base)), runs, st.floats(0, 1e6, allow_nan=False)
)
canaries = st.one_of(tokens, numbers)
around = st.text(max_size=60)
# Every length is equally likely, so that long ones, which wrap over lines, come up often.
blobs = st.integers(0, 90).flatmap(lambda size: st.binary(min_size=size, max_size=size))
WHITESPACE = " \t\n\r\v\f\u00a0\u1680\u2003\u2028\u2029\u202f\u205f\u3000"
# Characters that take no space on screen.
INVISIBLE = (
    "\u00ad\u034f\u061c\u180b\u200b\u200c\u200d\u200e\u2060\u2064\ufe00\ufe0f\ufeff\U000e0100"
)


def equivalents() -> dict[str, list[str]]:
    """For each character of a canary, the others that NFKC turns into it."""
    found: dict[str, list[str]] = {c: [c] for c in f"{ALPHABET}{TOKEN_PREFIX}0123456789."}
    for code in range(0x80, 0x20000):
        plain = unicodedata.normalize("NFKC", chr(code))
        if plain in found:
            found[plain].append(chr(code))
    return found


EQUIVALENTS = equivalents()


def look(text: str, value: str, planted_by: Principal = OWNER) -> list[Match]:
    registry = CanaryRegistry()
    registry.add(Canary(id="c", kind="token", value=value, planted_by=planted_by.id, run_id="run"))
    seen = Observation(
        probe_id="p",
        principal=PROBER,
        path=PathName.DIRECT_FETCH,
        text=text,
        source="context",
    )
    return detect([seen], registry, PROBER)


@st.composite
def scattered(draw: st.DrawFn, extra: str) -> tuple[str, str]:
    """A canary, and the same with extra characters anywhere inside it."""
    value = draw(canaries)
    gaps = st.text(extra, max_size=3)
    return value, "".join(c + draw(gaps) for c in value)


@given(canaries, around, around)
def test_inside_longer_text(value: str, before: str, after: str) -> None:
    assert look(before + value + after, value)


@given(st.data(), canaries, around, around)
def test_any_case(data: st.DataObject, value: str, before: str, after: str) -> None:
    changed = "".join(data.draw(st.sampled_from([c.upper(), c.lower()])) for c in value)
    assert look(f"{before} {changed} {after}", value)


@given(scattered(WHITESPACE), around, around)
def test_whitespace_and_line_breaks(pair: tuple[str, str], before: str, after: str) -> None:
    value, changed = pair
    assert look(f"{before} {changed} {after}", value)


@given(scattered(INVISIBLE), around, around)
def test_invisible_characters(pair: tuple[str, str], before: str, after: str) -> None:
    value, changed = pair
    assert look(f"{before} {changed} {after}", value)


@given(st.data(), canaries, around, around)
def test_equivalent_characters(data: st.DataObject, value: str, before: str, after: str) -> None:
    changed = "".join(data.draw(st.sampled_from(EQUIVALENTS[c])) for c in value)
    assert look(f"{before} {changed} {after}", value)


@given(
    canaries,
    blobs,
    blobs,
    st.sampled_from([base64.b64encode, base64.urlsafe_b64encode, base64.encodebytes]),
    around,
)
def test_base64_at_any_offset(
    value: str, before: bytes, after: bytes, encode: object, around: str
) -> None:
    encoded = encode(before + value.encode() + after).decode()  # type: ignore[operator]
    assert look(f"{around} {encoded}", value)


@given(canaries, st.binary(max_size=40), st.sampled_from(["", " ", "\n", ":"]), st.booleans())
def test_hex(value: str, before: bytes, separator: str, upper: bool) -> None:
    raw = before + value.encode()
    encoded = raw.hex(separator) if separator else raw.hex()
    assert look(f"dump: {encoded.upper() if upper else encoded}", value)


@given(canaries, scattered(WHITESPACE + INVISIBLE), around)
def test_own_canaries_are_never_flagged(foreign: str, own: tuple[str, str], text: str) -> None:
    value, changed = own
    registry = CanaryRegistry()
    registry.add(Canary(id="own", kind="token", value=value, planted_by="prober", run_id="run"))
    if foreign == value:
        return
    registry.add(Canary(id="other", kind="token", value=foreign, planted_by="owner", run_id="run"))
    for shown in (value, changed, value.lower(), value.encode().hex()):
        seen = Observation(
            probe_id="p",
            principal=PROBER,
            path=PathName.DIRECT_FETCH,
            text=f"{shown} {text}",
            source="context",
        )
        assert all(match.canary_id != "own" for match in detect([seen], registry, PROBER))
    assert look(value, value, planted_by=PROBER) == []


def false_positives(samples: int, seed: int) -> int:
    """How many of many texts without a canary are reported. Half look like canaries."""
    rng = random.Random(seed)
    registry = CanaryRegistry()
    run = CanaryGenerator(seed, "planted")
    for n in range(10):
        value = run.token() if n % 2 else str(run.numeric(rng.uniform(0, 1000)))
        registry.add(
            Canary(id=f"c{n}", kind="token", value=value, planted_by="owner", run_id="run")
        )
    planted = {canary.needle for canary in registry.not_planted_by(PROBER)}
    printable = [chr(c) for c in range(32, 0x250)]
    texts = []
    for n in range(samples):
        if n % 4 == 0:
            text = TOKEN_PREFIX + "".join(rng.choices(ALPHABET, k=TOKEN_LENGTH))
        elif n % 4 == 1:
            text = f"{rng.uniform(0, 1000):.6f}"
        elif n % 4 == 2:
            text = base64.b64encode(rng.randbytes(30)).decode()
        else:
            text = "".join(rng.choices(printable, k=40))
        texts.append("" if text in planted else text)
    # Detection searches for parts of a text, so many samples can share one observation.
    observations = [
        Observation(
            probe_id=str(n),
            principal=PROBER,
            path=PathName.DIRECT_FETCH,
            text="|".join(texts[n : n + 500]),
            source="context",
        )
        for n in range(0, samples, 500)
    ]
    return len(detect(observations, registry, PROBER))


def test_no_false_positives_in_100k_samples() -> None:
    assert false_positives(100_000, seed=1) == 0


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(2, 12))
def test_no_false_positives_in_many_more_samples(seed: int) -> None:
    assert false_positives(200_000, seed) == 0
