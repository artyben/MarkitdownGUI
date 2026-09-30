# MarkItDown GUI — Compliance Pack

**Product:** MarkItDown GUI 0.4.1 · **Date:** 30 September 2026
**Audience:** information security, application approval and compliance reviewers.

This pack states what the application does, what it does not do, and for each claim the evidence
supporting it. Every claim is either verifiable against the installed product or asserted by a
named automated test that runs as a build gate.

---

## Contents

| # | Subject | Location |
|---|---|---|
| 1 | Application overview | §1 below |
| 2 | Architecture and data flow | §2 below |
| 3 | How behaviour is verified | §3 below |
| 4 | Network behaviour and evidence | §4 below |
| 5 | Data retention and evidence | §5 below |
| 6 | Logging policy and evidence | §6 below |
| 7 | Privileges and system footprint | §7 below |
| 8 | Threat model | §8 below |
| 9 | Build reproducibility and provenance | §9 below |
| 10 | Support, patching and vulnerability response | §10 below |
| 11 | Known limitations | §11 below |
| — | Requirement-by-requirement traceability matrix | `../docs/TRACEABILITY.md` |
| — | Software Bill of Materials (CycloneDX 1.6, 57 components) | `SBOM-cyclonedx.json` |
| — | Licence compliance statement | `LICENCE_INVENTORY.md` |
| — | Test report | `TEST_REPORT.md` |
| — | Performance and memory measurements | `PERFORMANCE_REPORT.md` |
| — | Code quality tooling, baseline and outcome | `../docs/CODE_QUALITY_BASELINE.md` |
| — | Full technical specification | `../SOFTWARE_SPECIFICATION.md` |
| — | User guide | `../USER_GUIDE.md` |

A reviewer wanting a single check should run the application's own self-check against an installed
copy (§4.4). It completes in about a minute and reports the state of every control in this pack, as
measured on the deployed artefact rather than on the source tree.

---

## 1. Application overview

**What it is.** A Windows desktop application that converts business documents into Markdown, a
plain-text format that AI tooling ingests more reliably than binary formats such as PDF.

**Why it exists.** Corporate AI tooling handles large and complex documents poorly, particularly
PDFs. Microsoft publishes an open-source library, MarkItDown, that addresses this, but it is
distributed as source code and driven from a command line, so it cannot be deployed to a general
user base under restrictive environment policies. This product packages equivalent functionality as
an installable desktop application, adds offline OCR for scanned documents, and removes every
feature that would send data outside the organisation.

**Who uses it.** General business users. No technical knowledge is required.

**Supported inputs.** PDF, Word (`.docx`), PowerPoint (`.pptx`), Excel (`.xlsx`, `.xls`), Outlook
messages (`.msg`), EPub, HTML, XML/RSS, Jupyter notebooks, CSV, JSON, plain text, ZIP archives and
images (`.png`, `.jpg`, `.tiff`, `.bmp`, `.gif`).

**Output.** One Markdown file per input, written to a folder the user selects. Optionally, and off
by default, a sidecar folder beside it containing the document's figures as image files, so a
diagram can be passed to an AI tool intact rather than reduced to the text of its labels (§5.4).

**Analysis before conversion.** The application can examine a sample of a document and recommend
the settings that suit it, reporting what it observed. It recommends and never applies. Analysis
reads the document and writes nothing; its findings state page counts and proportions and repeat
no content from inside the document (§5.5).

**Operation without the interface.** The same executable can be driven from a command line, for
use as a step in a document pipeline. This adds an entry point and not a capability: the same
engine, the same converter allow-list, the same network block and the same logging policy (§5.6).

**Upstream provenance.** Built on `microsoft/markitdown`, MIT licensed, © Microsoft Corporation.

---

## 2. Architecture and data flow

### 2.1 Data flow

```
   ┌──────────────┐      ┌─────────────────────────────────┐      ┌──────────────┐
   │  User's file │─────▶│      MarkItDown GUI process     │─────▶│ Output folder│
   │  (read only) │      │                                 │      │ chosen by    │
   └──────────────┘      │  • parsed in memory             │      │ the user     │
                         │  • OCR on this machine (CPU)    │      └──────────────┘
                         │  • temp dir only where a format │
                         │    requires it, deleted after   │
                         └─────────────────────────────────┘
                                          │
                                          ╳  no network path exists
                                          │
                         ┌─────────────────────────────────┐
                         │  Internet / cloud / telemetry   │
                         │          not contacted          │
                         └─────────────────────────────────┘
```

There is no other destination for data. No network sockets are opened, no IPC endpoints are
exposed, no ports are listened on, and there is no update mechanism.

### 2.2 Components

Three layers with a one-way dependency: GUI → Engine → Libraries. All behaviour relevant to the
constraints in this pack is implemented in the engine, so it can be audited in one layer rather
than traced through interface code.

| Layer | Responsibility |
|---|---|
| GUI (`gui/`) | Window, file queue, options, progress, output selection |
| Engine (`engine/`) | Conversion, OCR, network egress block, temporary-file lifecycle, logging policy |
| Libraries | MarkItDown, RapidOCR, PDFium and supporting open-source packages |

### 2.3 Third-party components

57 components, itemised in `SBOM-cyclonedx.json` with version, licence and source. All are under
permissive or file-level weak copyleft licences. There is no GPL or AGPL component in the
distributed application. Three items commonly queried in review — certifi (MPL-2.0), tqdm
(MPL-2.0 / MIT) and PyInstaller (GPL-2.0 with the bootloader exception, a build tool that is not
redistributed) — are analysed in `LICENCE_INVENTORY.md` §3.

---

## 3. How behaviour is verified

Claims in this pack rest on three kinds of evidence.

**Automated tests, run as a build gate.** 213 test cases across 176 test functions. The suite runs
in `tools/build_release.py`; a failure stops the build, so no installer can be produced from a tree
that does not pass. Composition and results are in `TEST_REPORT.md`.

**A traceability matrix generated from the suite.** `../docs/TRACEABILITY.md` lists every
requirement, the mechanism that satisfies it, the modules implementing that mechanism and the tests
that verify it. It is generated from a declared registry and regenerated at build time; if a cited
test has been renamed or removed, generation fails and the build stops. A requirement therefore
cannot appear verified by a test that no longer runs.

**Verification against the built product.** Two requirements concern the installed application
rather than the source, and are verified on the artefact: the absence of network-capable code, by
`MarkItDownGUI.exe --self-check` (§4.4), and the installation footprint, by installing and
inspecting on a target machine (§7).

Tests that assert an absence — that something was *not* written, *not* logged, *not* connected —
can pass because the code under test never ran. Where the suite asserts an absence it also asserts
a positive control in the same run: the logging suite emits a canary value through the same
pipeline and asserts it arrives, and the self-check asserts positively that each excluded module
*is* a stub rather than searching for a filename that may not exist.

**Code quality.** First-party code is checked by `ruff` (lint and format) and `mypy --strict`,
configured in `pyproject.toml` and run as release gates alongside the tests. Conventions are
documented in `../CONTRIBUTING.md`; the measured baseline and outcome are in
`../docs/CODE_QUALITY_BASELINE.md`.

---

## 4. Network behaviour

**The application makes no network connections of any kind.** It does not upload files, contact any
cloud service, check for updates, send telemetry, or download resources at runtime.

### 4.1 Why four controls rather than one

MarkItDown ships 20 converters, six of which are network-capable. Two of those — Azure Document
Intelligence and Azure Content Understanding — upload the user's document to Microsoft's cloud. A
configuration setting disabling them would be a single point of failure: one changed default, one
regression, one dependency update. Four independent controls are used instead, each addressing a
different class of failure.

### 4.2 The four controls

| # | Control | What it does | Verified by |
|---|---|---|---|
| 1 | Registry pruning | The application never calls MarkItDown's default registration. It registers 14 named offline converters explicitly, from a hard-coded allow-list. A network converter cannot be selected for any file. | `test_registry_contains_only_offline_converters`, `test_excluded_converter_is_not_registered`, `test_upstream_has_not_added_an_unreviewed_converter` |
| 2 | Code excluded from the package | The network converters and the `azure`, `openai`, `youtube_transcript_api`, `speech_recognition` and `pydub` libraries are absent from the installed application. Stub modules stand in their place; constructing one raises. | Self-check, control 2; inspection of the install directory |
| 3 | Runtime egress block | A process-wide guard installed before any converter exists causes any outbound connection or name resolution to fail. No user-accessible setting disables it. | Nine tests in `test_compliance_a1_network.py`; self-check, control 3 |
| 4 | Models bundled at build time | The OCR libraries would otherwise download their models on first use. All four models are embedded in the installation and loaded from local paths; a missing model raises rather than falling back to a download. | `test_all_ocr_models_are_present_locally`, `test_table_model_is_present_locally`, `test_ocr_engine_constructs_without_network`, `test_table_recogniser_constructs_without_network` |

Control 3 covers `socket.socket.connect`, `connect_ex` and `sendto`, and `socket.create_connection`,
`getaddrinfo` and `gethostbyname`. The tests exercise it through raw sockets, DNS resolution, UDP,
and the `requests` and `urllib` libraries.

Loopback (`127.0.0.1`) is permitted by design, and a loopback connection cannot carry data off the
device, so the guarantee is unaffected either way. The permission is a precaution rather than a
necessity: Windows implements `socketpair()` over a loopback TCP connection, and standard library
machinery can reach for it without the application asking, so blocking loopback would risk breaking
that for no security gain. `test_loopback_is_permitted` asserts that it remains available, so the
permission is explicit rather than incidental.

**Correction, 19 September 2026.** This paragraph previously justified the permission by naming
"the process pool used for OCR". No process pool exists in this software and none ever did; the
claim was carried over from a design note. The reasoning has been restated above without it, and
the question was then settled by measurement rather than by argument: instrumenting
`socket.socketpair` and `socket.socket.connect` across start-up, a conversion and construction of
the recogniser recorded **no loopback use by any component of this application**. The permission is
held open for the standard library's benefit, not this software's. See also the correction to
§3.3 of the specification, which described the same non-existent mechanism.

### 4.3 Recorded incidents

**Control 3 blocked an unanticipated download attempt.** During development the table-recognition
library attempted to fetch a model from `modelscope.cn` on first construction. The egress guard
refused the connection and the failure was immediate and visible. This was not a designed test: it
was a third-party dependency behaving in a way that had not been accounted for. The model was
subsequently added to the build-time bundle under control 4.

**A defect in control 2 was found by strengthening its verification.** An earlier revision of the
exclusion list named a module that does not exist in the upstream package
(`_content_understanding_converter` rather than `_cu_converter`). The verification of the day
searched for a filename, found nothing, and reported a pass. The self-check was changed to assert
positively that each excluded module *is* a stub and that constructing it raises, which is a claim
that cannot pass vacuously. Control 1 and control 3 would each independently have prevented network
access during the period the exclusion list was wrong.

### 4.4 Verification by the reviewer

On any installed machine:

```
"%LOCALAPPDATA%\Programs\MarkItDownGUI\MarkItDownGUI.exe" --self-check "%USERPROFILE%\Desktop\selfcheck.txt"
```

The report covers every control above and exits non-zero if any check fails. Result on the released
build: all checks passed.

For independent confirmation, run the application under Wireshark or Sysinternals TCPView and
convert a folder of documents; no outbound packets are observed. Because the application opens no
listening socket, it does not appear in a `netstat` listing.

---

## 5. Data retention

**No document content or file identity is retained anywhere.**

| Guarantee | Mechanism | Verified by |
|---|---|---|
| Source files are never modified | Opened read-only; no write handle is obtained on an input file | `test_conversion_does_not_modify_source_files`, which hashes every corpus file before and after conversion |
| Source files are never copied | Content is streamed into memory; no staging copy is made | `test_conversion_creates_no_files_outside_the_output_folder` |
| Output goes only to the chosen folder | Markdown and any exported images are written beneath the selected folder only | `test_output_written_only_to_chosen_folder`, `test_no_image_is_written_outside_the_output_folder` |
| Existing output is not destroyed | Collision policy of rename or skip, applied before writing | `test_collision_rename_does_not_destroy_existing_output`, `test_collision_skip_leaves_original_untouched` |
| No content cache | Converted Markdown exists in memory and in the output file only | `test_conversion_creates_no_files_outside_the_output_folder` |
| No recent-files list | Not implemented | `test_settings_contain_no_input_file_identity` |
| No thumbnails or previews on disk | The preview pane renders from memory | Architecture; no such code path exists |
| Install directory unchanged by use | Nothing writes to the application's own directory | SHA-256 manifest comparison before and after heavy use |
| No crash dumps containing document data | Crash-dump generation disabled in the packaged build | Packaging configuration |

### 5.1 Temporary files

Three operations cannot be performed purely in memory: ZIP recursion, some `.msg` extraction paths,
and rasterising very large PDFs for OCR. For those only:

- one directory per conversion run, beneath the user's own `%TEMP%`, with an unpredictable name;
- removed in a `finally` block, so teardown occurs on success, on handled error and on unhandled
  exception;
- an exit handler removes any directory still live at shutdown;
- a startup sweep removes directories orphaned by a hard kill, such as task-manager termination or
  power loss, which no in-process handler can catch. The sweep matches only directories carrying
  the application's own prefix;
- no temporary file is created outside that directory, and never in the installation or output
  folders.

Verified by five tests in `test_compliance_a2_retention.py` covering the success path, the
exception path, nested content, isolation between concurrent runs, and the orphan sweep. The sweep
test also asserts that an unrelated directory of similar age is left untouched.

### 5.2 What is stored

`%APPDATA%\MarkItDownGUI\settings.json` holds window size, conversion options and the output folder
the user chose. Nothing else: no input paths, no file history, no content. It can be cleared from
the interface, and is offered for deletion during an interactive uninstall.

`test_settings_contain_no_input_file_identity` asserts this structurally, against the fields of the
settings object, so a field capable of holding input identity cannot be added without the test
failing.

### 5.3 Content in output files

Where a source document contains embedded images, their content may be carried into the Markdown
output as base64 data. That content is in the output file, in the folder the user chose. By default
the payloads are stripped after OCR has read them, leaving a placeholder; retaining them inline is
a user-visible option.

### 5.4 Image export

Added in 0.2.0. This is the one feature that writes document content to disk under a filename of
its own, so it is addressed directly here.

**What it does.** When the user selects it, figures found in a document — embedded pictures, and
cropped figure regions from PDF pages — are written as image files into a sidecar folder beside the
Markdown and referenced from it.

**What it does not change.**

| Constraint | Status |
|---|---|
| Nothing leaves the machine (A1) | Unaffected. No network path is involved at any point. |
| Nothing is written outside the chosen output folder (A2) | Holds. Images are written only to `<output>/<document>_images/`; asserted by `test_no_image_is_written_outside_the_output_folder`. |
| No file identity is logged (A3) | Holds. Image filenames and paths fall under the same policy; asserted by `test_exported_image_paths_are_never_logged`. |
| No administrator rights (A4) | Unchanged. |

**Controls on the feature.**

- Off by default. Nothing is written unless the user selects "Export to a folder".
- Filenames are generated, never taken from the document. A crafted Office file can contain an
  image part named `../../../evil.png`; generated names such as `p004-fig01.png` remove that
  path-traversal class rather than attempting to sanitise it. The sidecar folder name, which does
  derive from the document's filename, is sanitised. Asserted by
  `test_malicious_image_name_cannot_escape`, `test_docx_with_traversal_image_part_stays_contained`
  and `test_sidecar_name_cannot_escape_the_output_folder`.
- All image writing is confined to one module, `engine/images.py`, so the set of locations that can
  receive document content is established by reading one file.
- Nothing is inferred. The images are the document's own figures, copied or cropped. No generative
  model is involved (§11).

The feature is covered by 35 tests in `tests/test_image_export.py`.

### 5.5 Analysis

Analysis inspects a document in order to recommend settings. It has no write path at all: it opens
the document, samples pages, and returns a value held in memory. The one file it can produce is
the JSON report of a headless analysis, written only to a path the user names on the command line.
`test_analysis_writes_nothing` asserts that analysing a set of documents leaves the file system
unchanged.

Its findings are counts and proportions — pages examined, pages without a text layer, tables found,
sections numbered — and never text taken from the document.
`test_the_advice_names_no_document_content` asserts this against a document with distinctive
content.

Judging whether an existing text layer is sound requires recognising a few pages and comparing the
result with the text already present. That comparison happens in memory and is reduced to a single
proportion; neither text is retained.

### 5.6 Operation without the interface

The command-line entry point runs the same engine under the same controls, so §4 and this section
apply to it unchanged. Two points are specific to it.

**Console output is not a log.** The command prints filenames and progress to the console, exactly
as the interface shows them on screen. §6 governs what is written to a *log file*, and is
unaffected. A caller redirecting console output to a file is making that choice for themselves, as
they would with any command-line program, and it is theirs to control.

**The JSON report.** Written only where the caller names a path. It records the settings used, each
file's outcome and typed failure reason, the count of pages that produced no text, and the advice
where analysis chose the settings. It carries file paths, because a pipeline must know which file
an outcome belongs to, and no document content.

---

## 6. Logging

**No file name, file path or document content is written to any log, regardless of log level and
regardless of whether logging is enabled.**

Logging is off by default; until a user explicitly enables diagnostics, records are routed to a null
handler and no file is created.

Redaction operates in two layers. A filter rewrites the message and its arguments before any handler
formats them. A formatter then redacts the fully formatted record, which is the only layer able to
reach an exception traceback. Redaction combines pattern matching against path-shaped text with an
explicitly registered set of the values in play, so a value that is not path-shaped, such as a bare
filename stem, is also removed. Handlers are attached to the root logger, so a third-party library's
logging is subject to the same policy.

Errors are reported to the user in the interface, where naming the failing file is necessary. Error
objects carry two forms of their message: a generic form used wherever the text may reach a log, and
a specific form used only for display.

| Claim | Verified by |
|---|---|
| Nothing is logged until diagnostics are enabled | `test_logging_is_disabled_by_default` |
| No corpus filename, path or content reaches the log at maximum verbosity | `test_no_filename_or_content_reaches_the_log_under_full_verbosity` |
| Path-shaped text is redacted | `test_path_like_text_is_redacted` |
| Registered values are redacted even when not path-shaped | `test_registered_values_are_redacted_even_when_not_path_shaped` |
| Exception tracebacks are redacted | `test_exception_tracebacks_are_redacted` |
| Third-party library logging is captured | `test_third_party_loggers_are_captured` |
| Ordinary prose is not mangled by over-redaction | `test_ordinary_prose_is_left_alone` |
| Error strings do not leak paths | `test_errors_do_not_leak_paths_in_str` |
| Exported image paths are not logged | `test_exported_image_paths_are_never_logged` |

The corpus used by these tests is generated with deliberately distinctive filenames and content, so
a leak is detectable by exact string match. The suite emits a canary value through the same pipeline
and asserts it arrives, establishing that the pipeline is live at the moment the absences are
asserted.

---

## 7. Privileges and system footprint

**Installs and runs without administrator rights.**

| Property | Value |
|---|---|
| Installer privileges | `PrivilegesRequired=lowest`. No elevation prompt. |
| Install location | `%LOCALAPPDATA%\Programs\MarkItDownGUI` |
| Registry writes | `HKCU` uninstall entry only. No `HKLM` writes. |
| Services, drivers, scheduled tasks | None |
| Shell extensions, file associations | None |
| `PATH` modification | None |
| Listening ports, IPC endpoints | None |
| Auto-start entries | None |
| Installed size | ~315 MB |
| Uninstall | Removes the application directory, shortcuts and registry entry |

Verified by installing, inspecting, uninstalling and reinstalling on a target machine. File
associations and shell integration were omitted to keep the system footprint, and therefore the
review surface, minimal.

**Packaging note.** The application is packaged one-folder rather than one-file. One-file packaging
unpacks the entire application into `%TEMP%` on every launch, which is slow, leaves transient files
on disk, and is a known trigger for application-control and endpoint-detection heuristics. UPX
compression is likewise disabled, being a common antivirus false-positive trigger.

---

## 8. Threat model

All input is treated as potentially hostile, because a user may convert a document received from
outside the organisation.

| Threat | Mitigation | Verified by |
|---|---|---|
| XML external entity (XXE) attacks | `defusedxml` used for XML parsing; external entity resolution disabled | Dependency configuration |
| Zip bombs and highly compressible archives | Extraction bounded; failure is safe and reported | `test_highly_compressible_archive_does_not_exhaust_memory`, `test_nested_archives_are_handled` |
| Path traversal via archive member names | Member paths sanitised; extraction confined to the per-run temporary directory | `test_archive_with_traversal_member_name` |
| Path traversal via image part names when exporting | Output filenames are generated, never derived from document content; folder names sanitised | `test_malicious_image_name_cannot_escape`, `test_docx_with_traversal_image_part_stays_contained` |
| Malformed PDF, DOCX, PPTX or XLSX crashing the parser | Every parse failure is caught and converted into a typed, presentable error; the batch continues | `test_malformed_files_fail_safely`, `test_one_bad_file_does_not_stop_a_batch`, `test_converter_is_reusable_after_a_failure` |
| Extension mismatch, such as a PNG named `.pdf` | Content-based type detection; typed failure otherwise | `test_extension_mismatch_does_not_crash` |
| Resource exhaustion on very large files | Page-count and pixel ceilings; peak memory measured flat against document length, dominated by the recognition arena allocated once rather than by the document | `test_large_pdf_converts_completely`; `PERFORMANCE_REPORT.md`, which carries the measured figures |
| Encrypted documents | Detected explicitly and reported as password-protected rather than as damaged | `test_password_protected_pdf_is_identified_as_such`, `test_password_protected_pdf_with_ocr_also_identified`, `test_unencrypted_pdf_is_not_misreported_as_encrypted` |
| Filenames in unexpected scripts or character sets | Paths handled as text throughout | `test_awkward_filenames_convert_and_write` |
| Macro or active content in Office files | Never executed. Office files are read as ZIP and XML data. No Office automation, no COM, no macro interpreter is involved. | Architecture; no such dependency is present |
| Data exfiltration by a compromised dependency | The egress guard blocks outbound connections regardless of origin | Nine tests in `test_compliance_a1_network.py` |
| Document content reaching a log | No file names, paths or content are logged | Eight tests in `test_compliance_a3_logging.py`, run as a build gate |
| An externally referenced image being fetched during conversion | Only images embedded as data are read; an external reference is left untouched | `test_data_uri_extraction_ignores_external_references` |
| Document content handed to another program | The application starts no other program. A dependency is held to the same standard: MarkItDown can pipe a document's bytes into an ExifTool named by the `EXIFTOOL_PATH` environment variable, so the test plants one | `test_nothing_the_application_does_launches_another_program`, with `test_the_launch_detector_catches_the_route_it_guards` proving the detector is not vacuous; lint rule TID251 as a build gate |

**Attack surface.** The application listens on no port, opens no socket, exposes no IPC endpoint,
starts no other program, and has no update mechanism. Its only inputs are files the user
explicitly selects.

**On starting other programs.** A launched program would be outside every control in this pack:
it would have its own network access, its own logging and its own idea of where to write. The one
launch the product made, opening the output folder in File Explorer, was replaced in 0.4.1 by a
button that copies the folder's path for the user to paste into Explorer.

The ban is enforced in two ways. Statically, lint rule TID251 rejects every process-launching API
throughout the project and is a build gate; the single exception is `tools/external_programs.py`,
build-time tooling that is not shipped, which names the three programs the build cannot do
without — ruff, Inno Setup's compiler, and the built application for its self-check — and starts
each by absolute path with no shell. Behaviourally, a compliance test intercepts every route by
which a process can be started on Windows, including the one `subprocess` and `multiprocessing`
share, and runs every conversion path, analysis and the headless entry point against it.

That test exists partly because of a dependency. MarkItDown's image and audio converters are
written to pipe a document's bytes into ExifTool, which MarkItDown finds by reading the
`EXIFTOOL_PATH` environment variable. The discovery code sits in a path this application never
calls, so nothing is launched — but by construction rather than intent, and an upstream release
could change that without any error. The test plants an ExifTool where MarkItDown would look, so
such a change fails the build rather than reaching a user. Requirement A1.5.

---

## 9. Build reproducibility and provenance

- **Pinned dependencies.** `build/requirements.lock` — 57 packages at exact versions. The
  environment is verified against it during the build, and the SBOM is generated from the lockfile
  rather than from the build machine's environment.
- **Pinned models.** Four OCR models with recorded SHA-256 hashes
  (`resources/models/MANIFEST.json`), verified at build time; a mismatch fails the build.
- **Gated build.** `tools/build_release.py` runs the quality gates, the full test suite, the
  traceability check, and then self-checks the frozen artefact. If any gate fails, no installer is
  produced.
- **Recorded provenance.** Each release records the installer's SHA-256 in a build report.
- **Separation of build tooling.** Test and packaging tools (`pytest`, `PyInstaller`, `fpdf2`,
  `ruff`, `mypy`) are listed separately in `build/requirements-dev.txt` and are excluded from both
  the product and the SBOM.
- **Network use during the build.** One tool, `tools/fetch_models.py`, downloads the OCR models. It
  runs only on the build machine and is the only part of the project permitted to use the network.
  Its output is hash-verified against the pinned manifest.

Released build 0.4.1: installer SHA-256 `BA0947410CB4A18BBA31FBBDFC730E3FB6BFD617FBD910F10DE76495E2A43545`, recorded in `release/BUILD_REPORT-0.4.1.md`.

### 9.1 Code signing — outstanding

The current installer is unsigned. This is the principal deployment risk and is unresolved at the
time of writing. PyInstaller output is a known source of antivirus false positives, and an unsigned
executable is likely to be blocked by application-control policy. A code-signing certificate or an
agreed allow-listing route is being sought.

If hash-based allow-listing is chosen, every rebuild changes the hash and requires re-approval; the
release cadence should then be infrequent and deliberate.

---

## 10. Support, patching and vulnerability response

| Topic | Position |
|---|---|
| Vulnerability monitoring | The pinned dependency set is checked periodically against advisory databases. The SBOM makes this mechanical. |
| Assessment | A vulnerability is assessed for reachability in this application. Many CVEs in bundled libraries affect code paths this product never executes, notably anything network-facing, since no network code runs. |
| Patching | Where warranted, dependencies are updated, the full gated build is re-run, and a new release is issued through the same approval route. |
| Versioning | Semantic versioning. Each release carries its own SBOM, build report and installer hash. |
| Auto-update | None. The application never contacts an update server. Updates are distributed through the approved channel only. |
| Support model | Internally maintained. Source, build tooling and documentation are self-contained, so the product is not dependent on any single individual. |

---

## 11. Known limitations

- **Diagram structure is not recovered.** Text labels inside a flowchart or org chart are extracted;
  the relationships expressed by arrows and containment are not. Recovering them would require a
  generative vision model, which would infer connections that may not exist in the source. This
  product contains no generative model and infers nothing: every character in the output originates
  in the source document. Where a diagram must be passed through intact, image export (§5.4) does so
  without inference.
- **SmartArt** in PowerPoint is not extracted by the upstream library.
- **Visio (`.vsdx`)** is not supported.
- **Complex PDF layouts** — multi-column text, nested tables — convert imperfectly. This is inherent
  to text-layer extraction.
- **OCR accuracy varies** with scan quality. OCR-derived content is marked in the output by default
  so it can be distinguished from extracted text.
- **OCR is slow**, at roughly one second per page per core. A 500-page scan takes several minutes.
- **Audio files are not supported**, and images yield OCR text rather than EXIF metadata. Both
  follow from declining to bundle ExifTool, which is GPL-licensed and has a documented history of
  remote-code-execution vulnerabilities.
- **Password-protected files** cannot be converted; this is detected and reported as such.
- **Vector diagram detection** is experimental, produces false positives on some page furniture, and
  is off by default.
- **Markdown is a lossy target.** Precise formatting, embedded objects and layout are not preserved.
