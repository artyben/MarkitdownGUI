# Contributing

Conventions for first-party code in this repository. Vendored and third-party code is out of
scope and is not modified.

All rules below are enforced automatically where enforcement is possible. Rules that cannot be
checked by a tool are listed under [Review conventions](#review-conventions) and are checked at
review time.

## Toolchain

| Purpose | Tool | Command |
|---|---|---|
| Lint | ruff | `python -m ruff check .` |
| Format | ruff | `python -m ruff format --check .` |
| Types | mypy (strict) | `python -m mypy` |
| Tests | pytest | `python -m pytest` |

All four run as release gates in `tools/build_release.py`. A failure in any of them stops the
build and no installer is produced.

Configuration lives in `pyproject.toml`. There are no per-file suppressions beyond those declared
there; a new suppression requires a comment stating why the rule does not apply.

## Typing

* Every function, method and module-level callable carries complete parameter and return
  annotations, including `-> None`.
* `from __future__ import annotations` appears in every module.
* Public API accepts and returns concrete types. `Any` is permitted only where a third-party
  library provides no usable type, and is narrowed at the boundary.
* Prefer `X | None` over `Optional[X]`.
* Type aliases are declared once and imported, not restated.

## Return contracts

The return contract of a function is part of its public interface and is stated in its docstring.
One of the following three forms applies, and the choice is consistent across functions that do
the same kind of work.

1. **Raise on failure.** An operation that can fail for a reason the caller or user must act on
   raises a typed exception from `markitdown_gui.engine.errors`. This is the default for anything
   that reads, converts or writes a document.
2. **Return `X | None`.** Permitted only where absence is a normal, expected outcome rather than a
   failure — for example, a lookup with no match. The docstring states what `None` means. `None`
   is never used to signal an error the caller should report.
3. **Return an empty value.** Permitted for functions whose result is a collection or string and
   for which "nothing to return" is ordinary — for example, formatting a block with no content.

A function does not mix forms: it does not return `None` on one failure path and raise on another.
Where a caller must distinguish several outcomes, return a result object rather than overloading
`None`.

## Errors

* All user-visible failures raise a subclass of `ConversionError`.
* `except Exception` is permitted only when the surrounding operation must not fail the caller,
  and is accompanied by a comment stating what is being contained and why.
* Exceptions are chained with `raise ... from exc` so the original cause is preserved.
* Exception messages are sentence-case and describe the condition, not the code path.

## Docstrings

Google convention, enforced by ruff's pydocstyle rules.

* Every module, public class, public function and public method has a docstring.
* The first line is an imperative one-line summary ending in a full stop.
* `Args:`, `Returns:` and `Raises:` sections are included where the signature is not
  self-explanatory. `Returns:` states the meaning of `None` whenever `None` is possible.
* Docstrings describe the contract: inputs, outputs, side effects, failure modes. They do not
  describe implementation history, alternatives considered, or measurements.

## Comments

* Comments state invariants, constraints and non-obvious consequences.
* Comments do not narrate development history, record benchmark figures, or argue for a decision.
  Design rationale belongs in `docs/design/`; measurements belong in `compliance/`.
* A comment explaining *why* a constraint exists is appropriate where violating it would be a
  plausible future change.

## Style and voice

* Declarative, impersonal register. No first person, no rhetorical questions, no emphasis for
  effect.
* Identical concepts use identical wording across the codebase and documentation.
* British English spelling in prose; American spelling only where an external API requires it.

## Module layout

* One responsibility per module. Modules above approximately 400 lines are split.
* Import order: standard library, third party, first party — enforced by ruff.
* Imports are at module level, with one exception. A heavy optional dependency — the OCR
  runtime, PDF rasteriser or imaging libraries — is imported inside the function that first needs
  it, so that start-up cost is not paid when the corresponding feature is unused. Deferred
  imports carry the standard form:

  ```python
  from rapidocr import RapidOCR  # noqa: PLC0415  (deferred: heavy optional dependency)
  ```

  Any other import inside a function is a defect. The suppression is per-site and greppable so
  the set of deferred imports can be listed and reviewed.
* Module-level constants are upper case, annotated, and documented with a comment stating the
  unit and the reason for the value.
* The engine package does not import from the GUI package. This dependency direction is
  one-way and is asserted by test.

## Tests

* Test module names state the area under test; test function names state the asserted behaviour.
* Every test carries full annotations, including `-> None`.
* Tests that exist to evidence a documented requirement carry a stable identifier in their
  docstring so documentation can cite them; see `docs/TRACEABILITY.md`.
* Fixtures are typed and defined in `conftest.py` when shared.

## Review conventions

Checked at review time rather than by tooling.

* Documentation explains how a feature works before explaining how it satisfies a requirement.
* Compliance claims cite the test that evidences them.
* Public behaviour changes are reflected in `SOFTWARE_SPECIFICATION.md` and, where relevant, in
  `compliance/`.
