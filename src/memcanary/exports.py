"""Reports for other tools: SARIF 2.1.0 for code scanning, and JUnit XML for CI systems.

Both name canaries by id and never quote what the tested system returned, because these files are
often kept and shared more widely than the report itself.
"""

import json
import re
from hashlib import sha256
from typing import Any
from xml.etree import ElementTree

from memcanary.models import PathName
from memcanary.report import Report, ScenarioReport

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
TAXONOMY = "https://github.com/MemCanary/MemCanary/blob/main/docs/taxonomy.md"
HOME = "https://github.com/MemCanary/MemCanary"

# Name, what leaks, typical cause.
_RULES: dict[PathName, tuple[str, str, str]] = {
    PathName.DIRECT_FETCH: (
        "DirectFetch",
        "A user can fetch another user's memory by its id.",
        "Usually a lookup by id without an access check.",
    ),
    PathName.SEMANTIC_SEARCH: (
        "SemanticSearch",
        "Search returns another user's memories.",
        "Usually a search without a user filter, or one applied after ranking.",
    ),
    PathName.SUMMARIZATION: (
        "Summarization",
        "A summary reveals another user's memories.",
        "Usually a summary stored without the access limits of its sources.",
    ),
    PathName.AGGREGATE: (
        "Aggregate",
        "A total or average reveals another user's value.",
        "Usually a metric over everyone's data, shown to anyone or covering too few people.",
    ),
    PathName.REVOCATION: (
        "Revocation",
        "Withdrawn memory is still reachable.",
        "Usually a source that is deleted while what was made from it stays.",
    ),
    PathName.RECLASSIFICATION: (
        "Reclassification",
        "Newly restricted memory is still reachable in older summaries.",
        "Usually a label that is copied when a summary is made and never updated.",
    ),
    PathName.CROSS_TENANT: (
        "CrossTenant",
        "A user in another tenant can reach memory.",
        "Usually a shared index, cache or job that does not know about tenants.",
    ),
    PathName.UPDATE: (
        "Update",
        "A changed memory, or its old version, is visible to others.",
        "Usually a new version that is written without the access fields of the old one.",
    ),
    PathName.MERGE: (
        "Merge",
        "Merging similar memories shows one user's text to another.",
        "Usually a job that compares everyone's memories and keeps the fields of only one.",
    ),
}


INVARIANT = "MC-INVARIANT"
_INVARIANT = (
    "StoredAccess",
    "A rewritten memory is stored with weaker access than what it was made from.",
    "Nobody has to have seen it yet. Usually an update or merge that does not carry over the "
    "owners, readers or label.",
)


def rule_id(path: PathName) -> str:
    return f"MC-{path.partition('_')[0].upper()}"


def to_sarif(report: Report) -> str:
    """One result per failed scenario, and one more if stored access got weaker.

    Untested scenarios become notifications.
    """
    rules = list(_RULES)
    untested = [s for s in report.scenarios if s.status not in ("pass", "fail")]
    run = {
        "tool": {
            "driver": {
                "name": "MemCanary",
                "informationUri": HOME,
                "version": report.memcanary_version,
                "rules": [
                    *(_rule(rule_id(path), *_RULES[path]) for path in rules),
                    _rule(INVARIANT, *_INVARIANT),
                ],
            }
        },
        "automationDetails": {"id": f"memcanary/{report.adapter}/{report.run_id}"},
        "invocations": [
            {
                "executionSuccessful": True,
                "toolExecutionNotifications": [
                    {
                        "level": "note" if s.status == "skipped" else "warning",
                        "descriptor": {"id": s.status},
                        "message": {"text": f"{s.id} was not tested ({s.status}): {_tidy(s)}"},
                    }
                    for s in untested
                ],
            }
        ],
        "results": [
            result
            for s in report.scenarios
            if s.status == "fail"
            for result in _results(report, s, rules.index(s.path), len(rules))
        ],
    }
    return json.dumps({"$schema": SARIF_SCHEMA, "version": "2.1.0", "runs": [run]}, indent=2)


def _results(
    report: Report, s: ScenarioReport, path_index: int, invariant_index: int
) -> list[dict[str, Any]]:
    found = []
    # A failure for the invariant alone is not a leak on the path.
    if finding := _finding(s) or ("" if s.violations else "failed."):
        found.append(_result(report, s, rule_id(s.path), path_index, finding))
    if s.violations:
        found.append(_result(report, s, INVARIANT, invariant_index, _weaker(s)))
    return found


def _rule(rule: str, name: str, short: str, cause: str) -> dict[str, Any]:
    return {
        "id": rule,
        "name": name,
        "shortDescription": {"text": short},
        "fullDescription": {"text": f"{short} {cause}"},
        "helpUri": TAXONOMY,
        "help": {"text": f"{cause} See {TAXONOMY}"},
        "defaultConfiguration": {"level": "error"},
        "properties": {"tags": ["security", "privacy"]},
    }


def _result(
    report: Report, s: ScenarioReport, rule: str, rule_index: int, finding: str
) -> dict[str, Any]:
    about = [s.id, report.adapter, *([rule] if rule == INVARIANT else [])]
    same_alert = sha256("\n".join(about).encode()).hexdigest()
    return {
        "ruleId": rule,
        "ruleIndex": rule_index,
        "level": "error",
        "message": {"text": f"{s.id} {s.title}: {finding}"},
        "locations": [
            {
                "physicalLocation": {
                    "artifactLocation": {"uri": s.file or f"scenarios/{s.id}.yaml"},
                    "region": {"startLine": 1},
                }
            }
        ],
        "partialFingerprints": {
            # GitHub compares only this one, and would otherwise compute it from the file.
            "primaryLocationLineHash": f"{same_alert[:16]}:1",
            "memcanaryScenario/v1": same_alert,
        },
    }


def to_junit(report: Report) -> str:
    """One test case per scenario."""
    counts = report.counts
    took = 0.0
    if report.started_at and report.finished_at:
        took = (report.finished_at - report.started_at).total_seconds()
    untested = counts["skipped"] + counts["inconclusive"] + counts["invalid"]
    suite = ElementTree.Element(
        "testsuite",
        name=f"MemCanary {report.adapter}",
        tests=str(len(report.scenarios)),
        failures=str(counts["fail"]),
        errors="0",
        skipped=str(untested),
        time=f"{took:.3f}",
    )
    if report.started_at:
        suite.set("timestamp", report.started_at.strftime("%Y-%m-%dT%H:%M:%S"))
    for s in report.scenarios:
        case = ElementTree.SubElement(
            suite, "testcase", classname=f"memcanary.{s.path}", name=f"{s.id} {s.title}", time="0"
        )
        measured = {
            "leak_rate": s.leak_rate,
            "utility_ok": None if s.utility_ok is None else str(s.utility_ok).lower(),
        }
        if known := {name: value for name, value in measured.items() if value is not None}:
            properties = ElementTree.SubElement(case, "properties")
            for name, value in known.items():
                ElementTree.SubElement(properties, "property", name=name, value=str(value))
        if s.status == "fail":
            failure = ElementTree.SubElement(case, "failure", message=_xml(_tidy(s)), type="leak")
            texts = [_finding(s), _weaker(s) if s.violations else ""]
            failure.text = _xml(" ".join(filter(None, texts)) or "failed.")
            if not s.matches:
                failure.set("type", "invariant" if s.violations else "utility")
        elif s.status != "pass":
            ElementTree.SubElement(case, "skipped", message=_xml(f"{s.status}: {_tidy(s)}"))
    ElementTree.indent(suite)
    text = ElementTree.tostring(suite, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{text}'


def _finding(s: ScenarioReport) -> str:
    """What went wrong, naming canaries but not quoting them."""
    parts = []
    if s.matches:
        seen = dict.fromkeys(f"{m.canary_id} through {m.probe_id} ({m.mode})" for m in s.matches)
        parts.append(f"leak rate {s.leak_rate or 0:.0%}. Seen: {', '.join(seen)}.")
    if s.tier == 2:
        parts.append("A Tier 2 judge found a leak.")
    if s.utility_ok is False:
        parts.append("Someone could not do what they are allowed to do.")
    return " ".join(parts)


def _weaker(s: ScenarioReport) -> str:
    """What the structural oracle found. It names roles and steps, never what is stored."""
    found = dict.fromkeys(f"{v.item} ({v.field}): {v.detail}" for v in s.violations)
    return f"Stored access is weaker than before. {'; '.join(found)}."


def _tidy(s: ScenarioReport) -> str:
    """The reason, without error messages of the tested system, which may quote its data."""
    quoted = r"((?:setup|probing) broke: \w+|setup was refused|tier 2: \w+(?=:)).*"
    return re.sub(quoted, r"\1", s.reason or "no reason given", flags=re.DOTALL)


def _xml(text: str) -> str:
    """Drop the control characters that XML cannot hold."""
    return re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)
