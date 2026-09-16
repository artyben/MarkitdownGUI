"""Generate the traceability matrix from the requirements registry and the collected test suite.

The matrix maps each requirement to the mechanism that satisfies it, the modules implementing that
mechanism, and the tests that verify it. Every test named in the registry is checked against the
tests pytest actually collects, so the matrix cannot claim evidence that no longer exists.

Usage::

    python tools/generate_traceability.py            # write docs/TRACEABILITY.md
    python tools/generate_traceability.py --check    # verify only; write nothing

Exit status is non-zero if a declared test is missing, or if ``--check`` finds the committed
document out of date.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# The registry sits beside this script rather than in the installed package, so that it is not
# shipped. Importing it therefore requires this directory on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from requirements_registry import GROUPS, Requirement

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "docs" / "TRACEABILITY.md"


class TraceabilityError(RuntimeError):
    """A declared requirement cites evidence that does not exist."""


#: Collect node identifiers through a plugin rather than by parsing console output, whose
#: format under ``--collect-only`` differs between pytest versions.
_COLLECT_SCRIPT = """
import sys
import pytest


class _Recorder:
    def pytest_collection_modifyitems(self, items):
        for item in items:
            sys.stdout.write("NODE " + item.nodeid + "\\n")


sys.exit(pytest.main(["--collect-only", "-q", "--no-header"], plugins=[_Recorder()]))
"""

_NODE_PREFIX = "NODE "


@dataclass(frozen=True)
class Collected:
    """What pytest collects."""

    #: Distinct test functions, as ``module::function``.
    functions: set[str]
    #: Total collected items, counting each parametrised case separately.
    items: int


def collect_test_ids() -> Collected:
    """Return every test pytest collects.

    Raises:
        TraceabilityError: if collection fails or yields nothing.
    """
    result = subprocess.run(
        [sys.executable, "-c", _COLLECT_SCRIPT],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        message = f"Test collection failed:\n{result.stdout}\n{result.stderr}"
        raise TraceabilityError(message)

    functions: set[str] = set()
    items = 0
    for raw in result.stdout.splitlines():
        if not raw.startswith(_NODE_PREFIX):
            continue
        items += 1
        # Drop any parametrisation suffix; the registry names functions, not cases.
        functions.add(raw[len(_NODE_PREFIX) :].strip().replace("\\", "/").split("[", 1)[0])
    if not functions:
        message = "Test collection produced no test identifiers"
        raise TraceabilityError(message)
    return Collected(functions=functions, items=items)


def verify(collected: Collected) -> None:
    """Check every requirement against the collected suite.

    Raises:
        TraceabilityError: if a cited test is missing, or a requirement has no evidence.
    """
    problems: list[str] = []
    seen: set[str] = set()

    for group in GROUPS:
        for requirement in group.requirements:
            if requirement.id in seen:
                problems.append(f"{requirement.id}: duplicate requirement identifier")
            seen.add(requirement.id)

            if not requirement.verified_by and not requirement.other_evidence:
                problems.append(f"{requirement.id}: no evidence of any kind")

            for module in requirement.implemented_by:
                if not (ROOT / module).exists():
                    problems.append(f"{requirement.id}: no such module '{module}'")

            problems.extend(
                f"{requirement.id}: cites a test that no longer exists — '{test_id}'"
                for test_id in requirement.verified_by
                if test_id not in collected.functions
            )

    if problems:
        message = "Traceability registry is out of step with the codebase:\n  " + "\n  ".join(
            problems
        )
        raise TraceabilityError(message)


def _cited_tests() -> set[str]:
    return {
        test_id
        for group in GROUPS
        for requirement in group.requirements
        for test_id in requirement.verified_by
    }


def _requirement_section(requirement: Requirement) -> list[str]:
    lines = [
        f"### {requirement.id} — {requirement.statement}",
        "",
        requirement.mechanism,
        "",
    ]
    if requirement.implemented_by:
        modules = ", ".join(f"`{m}`" for m in requirement.implemented_by)
        lines += [f"**Implemented in:** {modules}", ""]
    if requirement.verified_by:
        lines += ["**Verified by:**", ""]
        lines += [f"- `{test_id}`" for test_id in requirement.verified_by]
        lines += [""]
    if requirement.other_evidence:
        lines += [f"**Further evidence:** {requirement.other_evidence}", ""]
    return lines


def render(collected: Collected) -> str:
    """Return the traceability document."""
    cited = _cited_tests()
    generated = datetime.now(UTC).strftime("%d %B %Y")

    lines = [
        "# Traceability Matrix",
        "",
        "Each requirement, the mechanism that satisfies it, the code implementing that mechanism,",
        "and the tests that verify it.",
        "",
        "This document is generated by `tools/generate_traceability.py` from",
        "`tools/requirements_registry.py`. Generation fails if any test named here is absent",
        "from the suite, so a renamed or deleted test breaks the build rather than leaving a",
        "requirement apparently verified by a test that no longer runs.",
        "`tools/build_release.py` regenerates it and fails if the committed copy is out of date.",
        "",
        f"**Generated:** {generated}",
        "",
        "## Summary",
        "",
        "| Measure | Count |",
        "|---|---|",
        f"| Requirements | {sum(len(g.requirements) for g in GROUPS)} |",
        f"| Test cases in the suite | {collected.items} |",
        f"| Distinct test functions | {len(collected.functions)} |",
        f"| Test functions cited as evidence | {len(cited)} |",
        "",
        "The case count exceeds the function count because some tests run once per input format.",
        "Tests not cited here verify behaviour at a finer grain than a requirement statement, or",
        "cover internal helpers. Citation is not coverage: a cited test is one that fails if the",
        "requirement is broken.",
        "",
        "## Index",
        "",
        "| ID | Requirement | Tests |",
        "|---|---|---|",
    ]
    for group in GROUPS:
        for requirement in group.requirements:
            count = len(requirement.verified_by)
            evidence = str(count) if count else "see below"
            lines.append(f"| {requirement.id} | {requirement.statement} | {evidence} |")
    lines.append("")

    for group in GROUPS:
        lines += [f"## {group.title}", "", group.summary, ""]
        for requirement in group.requirements:
            lines += _requirement_section(requirement)

    lines += [
        "## Requirements verified other than by test",
        "",
        "Two requirements concern the installed application rather than the source, and cannot be",
        "reached by a test running against the source tree. Both are verified against the built",
        "product: A1.2 by `MarkItDownGUI.exe --self-check`, which asserts the excluded modules",
        "are stubs and the cloud client libraries are absent; A4.1 by installing, inspecting and",
        "uninstalling on a target machine. Results are recorded in",
        "`compliance/COMPLIANCE_PACK.md`.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    """Entry point. Returns a process exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the registry and the committed document without writing",
    )
    args = parser.parse_args()

    try:
        collected = collect_test_ids()
        verify(collected)
    except TraceabilityError as exc:
        print(exc, file=sys.stderr)
        return 1

    document = render(collected)

    if args.check:
        if not OUTPUT.exists():
            print(f"{OUTPUT.relative_to(ROOT)} has not been generated", file=sys.stderr)
            return 1
        current = OUTPUT.read_text(encoding="utf-8")
        # The generation date changes on every run and is not a difference of substance.
        if _without_date(current) != _without_date(document):
            print(
                f"{OUTPUT.relative_to(ROOT)} is out of date; run tools/generate_traceability.py",
                file=sys.stderr,
            )
            return 1
        print(f"Traceability matrix is current ({len(_cited_tests())} tests cited).")
        return 0

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(document, encoding="utf-8")
    print(
        f"Wrote {OUTPUT.relative_to(ROOT)}: "
        f"{sum(len(g.requirements) for g in GROUPS)} requirements, "
        f"{len(_cited_tests())} of {len(collected.functions)} test functions cited."
    )
    return 0


def _without_date(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.startswith("**Generated:**"))


if __name__ == "__main__":
    sys.exit(main())
