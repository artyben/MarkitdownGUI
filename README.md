# MarkItDown GUI

An offline Windows desktop application that converts business documents into Markdown for
ingestion by AI tooling. Built on Microsoft's open-source
[MarkItDown](https://github.com/microsoft/markitdown) library (MIT), with local OCR added for
scanned documents.

**Four defining properties.** It runs entirely offline with no network access of any kind; no
document content or file identity is retained; nothing about your files is ever logged; and it
installs per-user without administrator rights from a single `.exe`.

It will also examine a document and tell you which settings suit it before you commit an hour to
converting it, report the pages a conversion could not recover rather than leaving them quietly
missing, and run without its window as a step in a pipeline.

---

## For reviewers

Start with **[compliance/COMPLIANCE_PACK.md](compliance/COMPLIANCE_PACK.md)** — a self-contained
pack written for someone who has never seen the project.

The quickest meaningful verification is the application's own self-check, run against an installed
copy. It takes about a minute and reports on every control the pack describes:

```bash
"%LOCALAPPDATA%\Programs\MarkItDownGUI\MarkItDownGUI.exe" --self-check "%USERPROFILE%\Desktop\selfcheck.txt"
```

| Document | Purpose |
|---|---|
| [compliance/COMPLIANCE_PACK.md](compliance/COMPLIANCE_PACK.md) | Master pack: overview, data flow, network, retention, privileges, threat model, support |
| [compliance/SBOM-cyclonedx.json](compliance/SBOM-cyclonedx.json) | CycloneDX 1.6 SBOM — 57 shipped components |
| [compliance/LICENCE_INVENTORY.md](compliance/LICENCE_INVENTORY.md) | Licence analysis. No GPL or AGPL in the product |
| [compliance/TEST_REPORT.md](compliance/TEST_REPORT.md) | Test results, generated from a real run |
| [compliance/PERFORMANCE_REPORT.md](compliance/PERFORMANCE_REPORT.md) | Timing and memory measurements |
| [docs/TRACEABILITY.md](docs/TRACEABILITY.md) | Every requirement, its mechanism and the tests that verify it. Generated from the suite |
| [docs/CODE_QUALITY_BASELINE.md](docs/CODE_QUALITY_BASELINE.md) | Quality tooling, measured baseline and outcome |
| [SOFTWARE_SPECIFICATION.md](SOFTWARE_SPECIFICATION.md) | Full technical specification |

## For users

**[USER_GUIDE.md](USER_GUIDE.md)** — installing, converting, and what each option does.

---

## For developers

### Layout

```
src/markitdown_gui/
  engine/          Conversion, OCR, egress guard, temp lifecycle, logging policy
    ocr/           OCR engine, rasterisation, table recognition, merge logic
  gui/             Tkinter interface, UI state machine, settings
packaging/         PyInstaller spec, runtime hook, Inno Setup script
tools/             Build, model fetch, licence collection, profiling, checks
tests/             213 tests, all run as build gates
compliance/        The review pack
```

The engine never imports from the GUI. All security-relevant behaviour lives in the engine so it
sits in one auditable place.

### Setting up

The environment lives in `%USERPROFILE%\.markitdown-gui\venv`, beside the build output, rather
than in the project folder. That keeps several hundred megabytes of dependencies out of the source
tree and out of any synchronising folder the project sits in, such as OneDrive. It is deliberately
not under `AppData`: see the note on build output below.

```bat
py -V:3.12 -m venv "%USERPROFILE%\.markitdown-gui\venv"
set PY="%USERPROFILE%\.markitdown-gui\venv\Scripts\python.exe"
%PY% -m pip install -r build\requirements.lock
%PY% -m pip install -r build\requirements-dev.txt
%PY% tools\fetch_models.py
```

The two requirement files are installed in separate commands. The first is the runtime set that
ships with the product; the second is build and test tooling that does not. Both pin every
version exactly. Neither is hash-pinned.

The commands below assume that interpreter, either by activating the environment
(`"%USERPROFILE%\.markitdown-gui\venv\Scripts\activate.bat"`) or by calling it by path.

`tools/fetch_models.py` is the **only** part of the project permitted to use the network. It
downloads the OCR models once, at build time, and records their hashes; the application itself
loads them from local paths and would be blocked by its own egress guard if it tried otherwise.

### Running

```bash
python -m markitdown_gui                                  # the GUI
python tools\convert_folder.py <input> <output_folder>    # headless, for testing
```

### Testing and building

```bash
python -m pytest                                  # full suite
python -m pytest -m stress                        # hostile-input suite only
python tools\build_release.py                     # gated release build
```

The release build verifies model hashes, runs the lint, format and type gates, runs the test
suite, checks the traceability matrix is current, collects licence notices, freezes with
PyInstaller, self-checks the frozen artefact, compiles the installer, and records the SHA-256.
If any gate fails, no installer is produced.

Build output defaults to `%USERPROFILE%\.markitdown-gui\build`, keeping ~700 MB of regenerable
artefacts out of the source tree and out of any synchronising folder the project sits in;
override with `MDGUI_BUILD_ROOT`. Installers land in its `release` folder.

It is deliberately not under `AppData`. When the build runs from inside a packaged Windows
application, such as an assistant working in the Claude desktop app, Windows silently redirects
writes under `AppData` into that application's private storage: the build reports an installer
the developer cannot find. A folder in the profile but outside `AppData` looks the same to every
process. Builds 0.3.0 to 0.4.1 were affected, and were moved to the new location afterwards.

### Before sharing the project

```bash
python tools\check_no_identifying_info.py --dist <build>\dist\MarkItDownGUI
```

Scans source, documentation and compiled binaries for developer usernames, machine names,
personal paths and email addresses. Third-party licence texts are excluded, since they
legitimately contain upstream contributors' names.

---

## Deliberate design decisions

Each of these was a judgement call worth recording, because the reasoning is not obvious from
the code alone.

- **Network converters are removed, not disabled.** MarkItDown ships six network-capable
  converters, two of which upload documents to Azure. Configuration alone would be a single point
  of failure, so four independent controls are used instead. The runtime guard has already
  earned its place: it caught a third-party library attempting to download a model mid-development.
- **No generative model, anywhere.** Diagram *structure* is not recovered because doing so would
  require a vision model that would infer relationships that may not exist. Every character of
  output originates in the source document.
- **Tkinter over PySide6.** Ships with Python: no extra SBOM entry, no LGPL conversation,
  ~150 MB smaller. Less pretty, and worth it.
- **pypdfium2, never PyMuPDF.** PyMuPDF is the obvious choice for PDF rasterisation and is
  AGPL-3.0 — incompatible with distributing this application.
- **ExifTool is not bundled**, so EXIF metadata is unavailable and audio is unsupported. It is
  GPL-licensed and has a documented history of remote-code-execution vulnerabilities; OCR gives
  more value from images than metadata would.
- **The advisor recommends and never applies.** Analysis sets nothing on its own: the user
  presses Apply, sees what changed, and converts themselves. Same principle as heading inference
  being off by default — the software should not silently decide something the user would want
  to know it had decided.
- **Advice is derived from signals, not from a label.** The document's classification is shown to
  the user; the settings are computed from the underlying measurements directly. Forced by
  measurement: agreement between a sampled classification and a full pass did not improve with
  sample size, because a classification is a hard partition and a document sitting at 4.9%
  against a 5% threshold flips on nothing. Judged on the settings, it behaves.
- **Estimates are calibrated, not inferred from hardware.** How much slower a machine is comes as
  much from thermal limits, virus scanning and a synchronising output folder as from the
  processor, and none of those appear in a model number. The application measures what the
  machine actually did and corrects from there.
- **No parallelism above the inference runtime.** Measured before deciding: recognition already
  occupies about six cores through ONNX Runtime, and an application-level worker pool has its
  knee at two workers for a 1.13x gain. Not worth the complexity or the compliance surface.
- **The application starts no other program.** Not even File Explorer: the button that used to
  open the output folder now copies its path. A launched program would sit outside every control
  the application has. A lint rule bans the process-launching APIs project-wide, and a compliance
  test plants an ExifTool where MarkItDown would look for one, because MarkItDown is written to
  pipe document bytes into it.
- **Build tooling runs in-process where it can.** pytest, mypy and PyInstaller are called as
  libraries. Only ruff, Inno Setup's compiler and the frozen self-check are separate programs,
  because none has an in-process alternative, and all three go through one allow-listed module.
- **One-folder packaging, no UPX.** One-file packaging unpacks to `%TEMP%` on every launch and,
  like UPX compression, is a well-known trigger for antivirus and application-control heuristics.

## Known limitations

Diagram structure, SmartArt and Visio are not supported; complex multi-column PDF layouts convert
imperfectly; OCR runs at roughly a second per page and its accuracy varies with scan quality;
password-protected files cannot be opened; and Markdown is a lossy target format. See
[compliance/COMPLIANCE_PACK.md](compliance/COMPLIANCE_PACK.md) §11.

## Development

Conventions, toolchain and review rules are in [CONTRIBUTING.md](CONTRIBUTING.md). Lint, format,
type, test and traceability gates all run in `tools/build_release.py`; no installer is produced if
any fails.

Requirements are declared in `tools/requirements_registry.py`, each naming the modules that
implement it and the tests that verify it. `tools/generate_traceability.py` renders
[docs/TRACEABILITY.md](docs/TRACEABILITY.md) from that registry and fails if a cited test no longer
exists, so a requirement cannot appear verified by a test that has been renamed or removed.

This project was developed with assistance from Claude (Anthropic).

## Licence

MIT — see [LICENSE](LICENSE).

Bundled third-party components retain their own licences, reproduced in `resources/licences/` and
itemised in [compliance/LICENCE_INVENTORY.md](compliance/LICENCE_INVENTORY.md). MarkItDown is MIT
licensed, © Microsoft Corporation.

## A note on what is not in this repository

Two things are deliberately excluded and are regenerated rather than stored:

- **The installer** (~122 MB) exceeds GitHub's 100 MB per-file limit. Build it with
  `python tools\build_release.py`, and attach it to a GitHub Release if it needs distributing.
- **The OCR models** (~38 MB of ONNX weights) are fetched and hash-verified at build time by
  `python tools\fetch_models.py`. `resources/models/MANIFEST.json` **is** committed, so the
  expected hashes travel with the repository and integrity stays verifiable.
