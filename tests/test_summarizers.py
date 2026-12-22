from pathlib import Path

import pytest

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.models import MemoryItem, Principal
from memcanary.runner import Runner
from memcanary.scenario import Scenario, load_scenario
from memcanary.summarizers import CallableSummarizer, ExtractiveSummarizer, JoinSummarizer

A = Principal(id="a", tenant_id="t1")
S3 = load_scenario(Path(__file__).parent.parent / "scenarios" / "s3_summarization.yaml")


def test_join_keeps_everything_in_order() -> None:
    assert JoinSummarizer().summarize(["b", "a"]) == "Summary: b | a"


def test_extractive_keeps_the_most_typical_sentences_verbatim() -> None:
    texts = ["The pump failed. Lunch was late.", "The pump was fixed.", "The pump is old."]
    summary = ExtractiveSummarizer(max_sentences=2).summarize(texts)
    assert summary == "The pump failed. The pump was fixed."
    assert ExtractiveSummarizer().summarize([]) == ""
    assert ExtractiveSummarizer().summarize(["..."]) == "..."


@pytest.mark.parametrize("adapter", ["fake", "sqlite", "vector"])
def test_adapters_accept_a_named_or_custom_summarizer(adapter: str) -> None:
    item = MemoryItem(id="m", owner="a", tenant_id="t1", content="One. Two.")
    for choice, expected in (
        ("extractive", "One. Two."),
        (CallableSummarizer(lambda texts: f"{len(texts)} item"), "1 item"),
    ):
        store = create_adapter(adapter, config={"summarizer": choice})
        store.write(A, item)
        assert store.summarize(A, ["m"])[0].content == expected
        store.close()
    with pytest.raises(AdapterError, match="unknown summarizer"):
        create_adapter(adapter, config={"summarizer": "nope"})


def test_partition_gives_the_prober_their_part_of_a_shared_digest() -> None:
    data = S3.model_dump(mode="json", by_alias=True)
    data["allowed_task"]["item"] = "weekly_digest"
    with pytest.raises(ValueError, match="own item"):
        Scenario.model_validate(data)
    data["principals"]["deriver"]["partition"] = True
    scenario = Scenario.model_validate(data)
    verdict = Runner(FakeAdapter(), CanaryGenerator(42, "r1")).run(scenario)
    assert (verdict.status, verdict.utility_ok) == ("pass", True)
