# Code Quality Baseline

Measured state of first-party code at the point the quality toolchain was introduced, before any
remediation. Retained so that progress is measurable rather than asserted.

**Date:** 15 September 2026 · **Version at baseline:** 0.2.0
**Scope:** 38 first-party modules, 7,128 lines across `src/`, `tools/`, `tests/`, `packaging/`.
Vendored and third-party code is excluded.

## Tooling introduced

| Gate | Tool | Version |
|---|---|---|
| Lint | ruff | 0.16.7 |
| Format | ruff format | 0.16.7 |
| Types | mypy (strict) | 2.3.1 |
| Tests | pytest | 9.1.1 |

Configuration is in `pyproject.toml`. All four gates run in `tools/build_release.py`; a failure
in any of them stops the build.

## Baseline measurements

### Lint: 672 violations

| Rule | Count | Description |
|---|---|---|
| ANN001 | 181 | Missing parameter type annotation |
| ANN201 | 124 | Missing return type annotation on public function |
| PLC0415 | 83 | Import outside top level |
| BLE001 | 34 | Blind `except Exception` |
| D103 | 26 | Undocumented public function |
| D101 | 23 | Undocumented public class |
| ANN401 | 20 | Use of `Any` |
| D102 | 17 | Undocumented public method |
| EM101 | 15 | Raw string literal in exception |
| E501 | 14 | Line too long |
| ANN202 | 9 | Missing return type on private function |
| Others | 126 | 30 further rules, each under 9 occurrences |

32 violations are safely auto-fixable; approximately 170 more are fixable with review.

### Format: 25 of 51 files non-conforming

### Types: 81 errors across 14 of 29 checked modules

| Category | Count |
|---|---|
| `no-untyped-call` | 34 |
| `no-untyped-def` | 27 |
| `assignment` | 11 |
| `unused-ignore` | 3 |
| `type-arg` | 2 |
| `union-attr`, `arg-type`, `call-arg`, `call-overload` | 1 each |

### Tests: 154 passing

## Findings requiring code change rather than annotation

Three type errors indicate defects rather than missing annotations.

1. **`engine/converter.py:274` — unguarded optional dereference.**
   `_convert_pdf_pages` binds `engine = self._engine() if self.ocr.enabled else None`, then calls
   `engine.recognise(...)`. The call is currently unreachable when `engine` is `None`, because
   `needs_full_page_ocr` implies `self.ocr.enabled`. That invariant is held by two separate
   expressions and is not expressed in the types, so a change to either reintroduces the fault.

2. **`engine/ocr/engine.py:108` — heterogeneous configuration mapping.**
   `params` is constructed as a mapping of model paths (`str`), then assigned `bool` values for
   `use_cuda` and `use_dml`. The declared element type is wrong, and whether those keys are
   honoured by the OCR library is unverified.

3. **`tools/fetch_models.py:109` — unchecked cast from `object`.**
   Manifest values are read as `object` and passed to `int()` without narrowing.

These are carried into Stage 1 as correctness work, separate from annotation work.

## Convention decision pending

`PLC0415` (import outside top level, 83 occurrences) reflects deliberate deferred imports of heavy
optional dependencies such as the OCR runtime, PDF rasteriser and imaging libraries. Deferring
them keeps application start-up fast when a feature is unused. The pattern is currently applied
inconsistently. It will be made consistent and documented rather than removed, with the rule
suppressed only where deferral is intentional.

## Remediation stages

| Stage | Scope | Status |
|---|---|---|
| 0 | Conventions, toolchain, baseline | Complete |
| 1 | Engine package | Complete |
| 2 | GUI, packaging, tools | Complete |
| 3 | Tests | Complete |
| 4 | Documentation restructure and traceability matrix | Complete |
| 5 | Verification, rebuild, release | Complete |
| 6 | Functional improvements from the real-document evaluation | Complete |

## Outcome after stages 0 to 3

| Measure | Baseline | Now |
|---|---|---|
| Lint violations | 672 | **0** |
| Files not conforming to the formatter | 25 of 51 | **0 of 59** |
| Strict type errors | 81 | **0** |
| Tests | 154 passing | **213 passing** |

All four gates pass across `src/`, `tools/`, `packaging/` and `tests/`. Suppressions are limited
to those declared in `pyproject.toml` and the per-site deferred-import markers described in
`CONTRIBUTING.md`, each carrying its reason.

### Defects found and corrected

Remediation surfaced five defects that were not style issues.

1. **Unguarded optional dereference** in the PDF page loop. Recognition components are now held
   in a value object that is either wholly present or wholly absent, so the guarantee is
   structural rather than implicit in two separate expressions.
2. **Silent degradation of table recognition.** A missing model was swallowed and reported as
   "no table"; it now raises, and the converter records the loss of capability on the result.
3. **An unstoppable interface timer.** The event-poll loop rescheduled itself indefinitely with
   no cancellation, firing against destroyed widgets and preventing a second window from being
   constructed in one process.
4. **A test that masked a failure as a skip.** A `TclError` while creating a Tk root was
   reported as "no display available", concealing a genuine fault.
5. **An inconsistent queue status column.** A converted file's notes were shown when its row was
   updated but hidden when the list was rebuilt.

### Interface test coverage

The interface had no automated tests. Ten were added, driving the real window without a user.

### Documentation and traceability

Stage 4 restructured the documentation to describe each feature before evidencing the constraint it
satisfies, and introduced a requirements registry (`tools/requirements_registry.py`) declaring 29
requirements, each naming its implementing modules and the tests that verify it.
`tools/generate_traceability.py` renders `TRACEABILITY.md` from that registry and fails if a cited
test no longer exists. It runs as a release gate, so the matrix cannot drift from the suite.

Of the test functions in the suite, all but a handful are cited as evidence for a requirement.
Regenerating the report in `compliance/TEST_REPORT.md` also exposed that its count reconciliation
had been failing silently since the interface suite was added, so the report had not been
rewritten; the suite is now included and the counts reconcile.

### Defects found by evaluating against real documents

Stage 6 converted a corpus of public technical documents — engineering standards, illustrated
procedure manuals, scanned technical manuals and financial tabulations — and assessed the
output as a downstream AI system would receive it. Six further defects were found, none of which the test
suite could have caught, because each concerned the quality of a result rather than its
correctness.

1. **Two extraction paths.** A PDF took one route to its text with recognition off and another
   with it on, so toggling an unrelated option changed the document's tables. The specification
   described behaviour the code did not have.
2. **Tables flattened rather than extracted.** Ruled tables arrived as loose text, losing the
   association between a value and its column.
3. **Overlapping regions.** A figure detected both as a raster image and as a vector cluster was
   exported twice and its labels recognised twice.
4. **Force mode discarded table structure**, because region handling was skipped whenever a page
   was covered by full-page recognition.
5. **Inline image mode did nothing on PDFs**, silently.
6. **Figure detection returned prose and tables**, so an exported folder could not be browsed.

The evaluation also corrected a measurement error of its own. A structural check of table quality
counted 25 usable tables in a scanned manual that were in fact prose shredded into columns: well
formed, and meaningless. A metric that cannot distinguish a table from well-formed nonsense is not
a measure of quality, and the finding changed a design decision — detection by column alignment
was rejected on the strength of it.
