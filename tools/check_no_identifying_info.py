r"""Scan project files and built artefacts for identifying information.

Run before handing the project or a release to anyone outside the team:

    python tools\\check_no_identifying_info.py
    python tools\\check_no_identifying_info.py --dist C:\\path\\to\\dist\\MarkItDownGUI

Checks for developer usernames, machine names, email addresses, personal directory paths and
build-machine paths — in source, documentation, and (importantly) inside the compiled artefacts,
where PyInstaller can embed the build machine's absolute paths in bytecode.

Third-party licence texts under ``resources/licences/`` are excluded: they legitimately contain
the names of upstream contributors and must be retained to satisfy licence obligations.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: A labelled set of byte patterns to search for.
PatternList = list[tuple[str, re.Pattern[bytes]]]


def _local_identity_patterns() -> PatternList:
    r"""Patterns derived from *this* machine.

    Deliberately specific rather than generic. A blanket e-mail or ``C:\\Users\\*`` regex matches
    thousands of strings inside third-party wheels — upstream maintainer addresses, and the
    ``runneradmin`` paths that wheel publishers bake in from their own CI. That noise buries the
    only thing that actually matters here: whether *this developer's* identity has leaked into
    something being handed to an external reviewer.
    """
    patterns: PatternList = []

    def add_identifier(label: str, value: str | None) -> None:
        """Match an identifier only where it appears as a *path component*.

        A short username ("Ben", "dev", "amy") occurs as a substring of countless ordinary
        words — "verboten", "beneficial", "Bergdoll" — so a bare substring search produces
        pure noise. Requiring a path separator or delimiter either side finds real leaks and
        essentially nothing else.
        """
        if not value or len(value) < 2:
            return
        escaped = re.escape(value).encode()
        patterns.append(
            (label, re.compile(rb"(?i)(?:[\\/]|\bUsers[\\/]+)" + escaped + rb"(?:[\\/\"'\s]|$)"))
        )

    add_identifier("Developer username", os.environ.get("USERNAME") or os.environ.get("USER"))
    add_identifier("Machine name", os.environ.get("COMPUTERNAME"))

    profile = os.environ.get("USERPROFILE")
    if profile:
        patterns.append(("User profile path", re.compile(rb"(?i)" + re.escape(profile).encode())))

    # Personal cloud-sync and build directories that would reveal folder structure.
    patterns.append(("OneDrive path", re.compile(rb"(?i)[A-Za-z]:\\+[^\s\"'<>|]*onedrive")))
    patterns.append(
        ("Local build path", re.compile(rb"(?i)[A-Za-z]:\\+dev\\+markitdown[A-Za-z0-9_-]*"))
    )
    return patterns


#: Checked in project files only. Third-party wheels are full of upstream maintainers' addresses,
#: which are their metadata, not ours, and are not something we can or should strip.
PROJECT_ONLY_PATTERNS: PatternList = [
    (
        "Personal email address",
        re.compile(
            rb"(?i)[A-Za-z0-9._%+-]+@(?:gmail|outlook|hotmail|yahoo|icloud|live)\.[A-Za-z]{2,}"
        ),
    ),
]


PATTERNS: PatternList = _local_identity_patterns()

#: Files and directories that are permitted to match.
EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    "licences",  # third-party contributor names; required for licence compliance
    "release",  # compiled installer, scanned separately via --dist
    "build",  # generated dependency reports
}
EXCLUDED_NAMES = {
    "check_no_identifying_info.py",  # this file contains the patterns themselves
    "licences_full.md",
}

#: Text that looks like a match but is legitimate.
ALLOWED = [
    rb"(?i)C:\\+Users\\+Public",
    rb"(?i)C:\\+Path\\+To",
    rb"(?i)C:\\+Users\\+<",
    rb"(?i)C:\\+Users\\+testuser",
    rb"(?i)noreply@",
]

TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".txt",
    ".iss",
    ".spec",
    ".json",
    ".toml",
    ".cfg",
    ".ini",
    ".yaml",
    ".yml",
}


def is_allowed(match: bytes) -> bool:
    """Return whether *match* is one of the permitted false positives."""
    return any(re.search(pattern, match) for pattern in ALLOWED)


def scan_file(path: Path, patterns: PatternList | None = None) -> list[tuple[str, str]]:
    """Scan one file for identifying information.

    Args:
        path: File to scan.
        patterns: Patterns to apply. Defaults to the machine-derived patterns.

    Returns:
        One ``(label, matched_text)`` pair per finding. Empty if the file is clean or
        cannot be read.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return []

    findings: list[tuple[str, str]] = []
    for label, pattern in patterns if patterns is not None else PATTERNS:
        for match in pattern.finditer(data):
            text = match.group(0)
            if is_allowed(text):
                continue
            findings.append((label, text.decode("utf-8", "replace")))
    return findings


def walk(root: Path, *, text_only: bool, include_project_only: bool) -> list[tuple[Path, str, str]]:
    """Scan a directory tree.

    Args:
        root: Directory to scan.
        text_only: Whether to scan only text file types.
        include_project_only: Whether to apply the patterns that are checked in project
            files but not in third-party artefacts.

    Returns:
        One ``(path, label, matched_text)`` triple per finding.
    """
    patterns = PATTERNS + (PROJECT_ONLY_PATTERNS if include_project_only else [])
    results: list[tuple[Path, str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for filename in filenames:
            if filename in EXCLUDED_NAMES:
                continue
            path = Path(dirpath) / filename
            if text_only and path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            for label, text in scan_file(path, patterns):
                results.append((path, label, text))
    return results


def report(title: str, findings: list[tuple[Path, str, str]], root: Path) -> int:
    """Print a section of the report.

    Args:
        title: Section heading.
        findings: Findings to report.
        root: Directory paths are shown relative to.

    Returns:
        The number of distinct findings.
    """
    print(f"\n=== {title} ===")
    if not findings:
        print("  CLEAN - no identifying information found")
        return 0

    # Collapse duplicates so one repeated path does not produce hundreds of lines.
    grouped: dict[tuple[str, str], list[Path]] = {}
    for path, label, text in findings:
        grouped.setdefault((label, text), []).append(path)

    for (label, text), paths in sorted(grouped.items()):
        print(f"  [{label}] {text}")
        for path in sorted(set(paths))[:6]:
            try:
                print(f"      {path.relative_to(root)}")
            except ValueError:
                print(f"      {path}")
        if len(set(paths)) > 6:
            print(f"      ... and {len(set(paths)) - 6} more file(s)")
    return len(grouped)


def main() -> int:
    """Scan the project, and optionally a build, for identifying information.

    Returns:
        0 if clean, 1 if anything was found, 2 if the build path does not exist.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dist",
        type=Path,
        default=None,
        help="also scan a built application directory (all file types)",
    )
    args = parser.parse_args()

    issues = report(
        "Project source and documentation",
        walk(PROJECT_ROOT, text_only=True, include_project_only=True),
        PROJECT_ROOT,
    )

    if args.dist:
        if not args.dist.is_dir():
            print(f"\n--dist path not found: {args.dist}")
            return 2
        issues += report(
            "Built application (binaries and bytecode)",
            walk(args.dist, text_only=False, include_project_only=False),
            args.dist,
        )

    print("\n" + "=" * 60)
    if issues:
        print(f"RESULT: {issues} distinct item(s) need attention before sharing")
        return 1
    print("RESULT: CLEAN - safe to share")
    return 0


if __name__ == "__main__":
    sys.exit(main())
