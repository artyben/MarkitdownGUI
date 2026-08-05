# MarkItDown GUI — Software Specification

**Document version:** 1.0 · **Date:** 4 August 2026
**Purpose:** dual-purpose document. It is (a) the summary of the software for corporate security,
approval and compliance review, and (b) the authoritative build specification for the development
work.

---

# PART A — STATEMENT OF KEY REQUIREMENTS

> These four properties are the defining constraints of this product. Every design decision in
> this document is subordinate to them. Sections 5, 6 and 7 describe in detail how each is
> achieved and how it can be independently verified.

### A1 · Fully local operation — no internet connection required or used

The application performs **zero network communication**. It does not upload files, does not call
any cloud API, does not check for updates, does not send telemetry, and does not download models
or resources at runtime. All processing occurs on the user's machine using components bundled in
the installation package.

This is enforced by **four independent controls**: removal of network-capable converters from the
converter registry; exclusion of their code from the distributed package; a process-wide runtime
egress block; and pre-bundling of all machine-learning models at build time so that nothing is
ever fetched. See §5.

### A2 · No transfer, duplication or retention of user file content

User documents are read once, processed in memory, and written only to the output folder the user
explicitly selects. The application does not copy source files, does not cache content, does not
maintain a recent-files list, and leaves its own installation directory byte-for-byte unchanged by
use. Temporary files are created only where a format demands it, are confined to a per-run
directory, and are deleted deterministically including on error or crash. See §6.

### A3 · No logging of file names, paths or content

Diagnostic logging is disabled by default. When explicitly enabled by a user for troubleshooting,
it records only event types, error classes and durations — **never file names, file paths, or any
document content**. This is enforced by an automated test that fails the build if any log record
contains path-like or filename-like data. See §7.

### A4 · Standalone, single-package, non-administrator installation

The product is delivered as **one `.exe` installer** containing every component required to run,
including the Python runtime, all libraries, and all OCR models. It installs to the user's own
profile (`%LOCALAPPDATA%`), requires **no administrator rights**, installs no service, driver or
system component, and writes no registry keys outside `HKEY_CURRENT_USER`. See §9.

### Outstanding item — code signing

At the time of writing, the release artefacts are **unsigned**. Code signing and/or application
allow-listing is under discussion with the security team and will be folded in when a certificate
or allow-listing route is confirmed. This is tracked as the primary deployment risk. See §12.

---

# PART B — SOFTWARE SPECIFICATION

## 1. Product overview

**MarkItDown GUI** is a Windows desktop application that converts business documents into Markdown
for ingestion by AI tooling (Microsoft Copilot and similar). It is a graphical wrapper around
**MarkItDown**, an open-source document-conversion library published by Microsoft under the MIT
licence, extended with an offline OCR capability for scanned documents and images.

**Business justification.** Corporate AI tooling struggles to ingest large and complex documents,
particularly PDFs. MarkItDown solves this, but upstream is a command-line tool distributed as
source, which is not deployable to a general user base under restrictive corporate environment policies. This
product packages equivalent functionality as an approved, installable, offline desktop application.

**Users:** general business users. No technical knowledge assumed.

---

## 2. Functional scope

### 2.1 Supported input formats

| Category | Extensions | Handling |
|---|---|---|
| PDF | `.pdf` | Text-layer extraction; OCR for scanned pages and embedded images |
| Word | `.docx` | Text, headings, lists, tables; embedded images via OCR |
| PowerPoint | `.pptx` | Slide text, grouped shapes, **charts as data tables**, speaker notes; images via OCR |
| Excel | `.xlsx`, `.xls` | All sheets as Markdown tables |
| Outlook message | `.msg` | Headers and body |
| EPub | `.epub` | Chapter text |
| Web/markup | `.html`, `.htm`, `.xml`, `.rss` | Converted to Markdown |
| Notebook | `.ipynb` | Cells and outputs |
| Tabular / text | `.csv`, `.json`, `.txt`, `.md` | Direct conversion |
| Archive | `.zip` | Recursed; each supported member converted |
| Images | `.png`, `.jpg`, `.jpeg`, `.tiff`, `.bmp`, `.gif` | **OCR text and table recognition** (see §2.4) |

### 2.2 Output

One Markdown file per input, named `<originalfilename>.md`, written to a user-selected output
folder. A collision policy (prompt / overwrite / auto-rename) is applied when a file of that name
already exists.

**Optionally**, a sidecar folder `<originalfilename>_images/` beside it, containing the document's
figures as image files with references inserted at the corresponding points in the Markdown. This
is off by default and is described in §2.5.

### 2.3 Deliberately excluded functionality

The following upstream capabilities are **removed from the build** because they conflict with
requirement A1 or A2. They are not disabled by configuration — the code is absent from the
distributed package.

| Removed | Reason |
|---|---|
| YouTube transcript converter | Retrieves content from `youtube.com` |
| Wikipedia converter | Retrieves content from `wikipedia.org` |
| Bing search-results converter | Retrieves content from `bing.com` |
| Azure Document Intelligence converter | **Uploads the user's document to a Microsoft Azure endpoint** |
| Azure Content Understanding converter | **Uploads the user's document to a Microsoft Azure endpoint** |
| LLM image captioning | Transmits images to an external OpenAI-compatible API |
| Audio files (all handling) | See §2.4 |
| EXIF metadata extraction | See §2.4 |

## 2.4 Scope change: EXIF metadata and audio files

*Recorded 4 August 2026, during Phase 1 build verification. This supersedes the original scope,
which listed image and audio metadata as supported.*

**Finding.** MarkItDown does not extract EXIF metadata itself. Both its image and audio converters
delegate to **ExifTool, an external binary invoked as a subprocess**. Where no ExifTool path is
supplied the metadata call returns empty and the converter yields an essentially empty document.
Audio transcription is separately unavailable to us (§2.3). An audio converter with neither
capability would therefore produce empty output while appearing to succeed.

**Decision.** ExifTool is **not bundled**, and audio files are **not supported**. Three reasons:

1. **Licensing.** ExifTool is distributed under the Perl licence — Artistic *or* **GPL-1.0+**.
   Bundling it would introduce the only copyleft component in the product and undermine the clean
   licence position established in §4.
2. **Security.** It is an external native binary and a large Perl codebase with a documented
   history of remote-code-execution vulnerabilities — upstream MarkItDown explicitly checks the
   installed version against **CVE-2021-22204**. Shipping it would add materially to the attack
   surface for very little benefit.
3. **Value.** For the purpose of this product — preparing documents for AI ingestion — EXIF
   metadata (camera model, GPS, timestamps) has negligible value, whereas **OCR extracts the
   actual content of an image**, which is what matters. Images remain fully supported and are in
   fact better served than the original design proposed.

**Net effect on users:** images gain OCR text and table extraction but no longer report camera
metadata; audio files are reported as an unsupported format with a clear message, rather than
silently producing an empty file. Deliberately excluding a capability that cannot work correctly
is preferable to shipping one that fails quietly.

## 2.5 Image export

*Added in 0.2.0.*

Images are handled in one of three mutually exclusive modes, chosen in the interface:

| Mode | Behaviour |
|---|---|
| **Replace with a placeholder** *(default)* | Payloads are read (so they can be OCR'd) then dropped, leaving a short marker. Smallest output. |
| **Keep inline in the Markdown** | Base64 payloads remain in the `.md`. Faithful but large — a deck of screenshots can reach tens of MB. |
| **Export to a folder alongside** | Images are written to `<name>_images/` beside the Markdown and referenced from it. |

Two sub-options apply to export only, both off by default:

- **Also export whole scanned pages as images** — a full-page image for each scanned page. Off by
  default because a 500-page scan would produce roughly 1.5 GB. Where a page is exported, its
  individual regions are not: a scanned page *is* the figure, and exporting both would duplicate
  the same content under two names.
- **Also detect and export vector diagrams (experimental)** — see §2.5.2.

### 2.5.1 Why this exists

§9.3 explains that diagram *structure* cannot be recovered without a generative model that would
invent relationships. Exporting the figure as an image sidesteps the problem: the diagram is
handed over intact and a multimodal tool can look at it directly. **Nothing is inferred and
nothing is generated** — the guarantee in §9.3 is unaffected.

The image reference and the OCR text block are complementary and both are emitted: the text makes
the figure searchable for a text-only pipeline, the file lets a multimodal one see it.

### 2.5.2 Sources, and how figures are obtained

| Source | Method |
|---|---|
| Embedded pictures in DOCX, PPTX, XLSX, EPub, HTML | Original bytes written unchanged, preserving format. Re-encoding a JPEG as PNG would be both lossy and larger. |
| Figure regions in PDFs | The page is rendered and the figure's area cropped from it. |
| Standalone image files | The source file's own bytes. |
| Vector diagrams *(experimental)* | Clusters of vector primitives, cropped from the rendered page. |

**PDF figures are cropped from the rendered page rather than extracted as embedded objects.** The
crop is what a reader actually sees — correct scale, rotation, clipping and any overlaid
annotation — and it reuses the render already performed for OCR. Extracting the original object
is more faithful in resolution but far fiddlier (colour spaces, stencil masks, CMYK) and often
yields tiles rather than a recognisable figure. The trade-off is that a high-resolution photograph
is captured at the 300 dpi render rather than natively; acceptable, since the purpose is AI
ingestion rather than archival reproduction.

**Vector diagrams** are experimental because `page.images` finds only raster objects — a flowchart
exported from PowerPoint contains none — so regions are inferred by clustering the page's
rectangles, lines and curves. Page borders, table rules and header underlines can produce false
positives, which is why it is off by default and labelled experimental in the interface.

### 2.5.3 Constraints on what is written

- **Filenames are generated (`p004-fig01.png`, `img007.jpg`) and never derived from names inside
  the document.** A crafted DOCX can contain an image part called `../../../evil.png`; generating
  names removes that path-traversal class entirely rather than attempting to sanitise it. The
  sidecar folder name is derived from the document's filename and is sanitised for the same reason.
- **Identical images are written once** and referenced many times, so a logo repeated across fifty
  slides produces one file.
- **Undersized and near-uniform images are skipped** — bullets, rules and spacer graphics.
- **A per-document cap** guards against pathological files.
- **The folder is created only if an image is actually written**, so documents without figures
  leave no empty directories.
- References are **relative and URL-encoded**, so the Markdown and its images work as a pair
  wherever they are moved, including with spaces in the document name.

All writing is confined to `engine/images.py`, the only module in the application that writes
image data — which makes "where can document content be written?" a single-file audit.

---

## 3. Architecture

Three layers with a strict one-way dependency: **GUI → Engine → Libraries**. The engine has no
knowledge of the GUI and is fully testable headlessly. This separation exists specifically so that
the security-relevant behaviour (A1–A3) lives in one auditable layer.

```
markitdown_gui/
├── engine/                     # No GUI imports. Fully headless-testable.
│   ├── egress_guard.py         # A1 — process-wide network block
│   ├── registry.py             # A1 — builds the pruned converter set
│   ├── converter.py            # Orchestration; convert(path) -> Result
│   ├── coverage.py             # Per-page text-layer coverage analysis
│   ├── ocr/
│   │   ├── engine.py           # RapidOCR wrapper, local model paths
│   │   ├── raster.py           # pypdfium2 page rendering
│   │   ├── tables.py           # Table-structure recognition
│   │   └── merge.py            # OCR ⇄ MarkItDown merge logic
│   ├── tempspace.py            # A2 — per-run temp dir, guaranteed teardown
│   ├── safelog.py              # A3 — sanitising logger
│   └── errors.py               # Typed, user-presentable failures
├── gui/
│   ├── app.py                  # Main window: panes, controls, progress, worker thread
│   ├── state.py                # UI lock/unlock state machine
│   └── settings.py             # Persisted preferences (no file history)
├── resources/
│   ├── models/                 # Pre-bundled OCR models (A1)
│   └── licences/               # Third-party licence texts
├── tests/
└── packaging/
    ├── markitdown_gui.spec     # PyInstaller
    └── installer.iss           # Inno Setup
```

---

## 4. Third-party components and licensing

### 4.1 Summary position

Every component is under a **permissive licence** (MIT, BSD, Apache-2.0, PSF or equivalent).
There is **no strong copyleft obligation on the distributed application**. Two components warrant
explicit explanation and are addressed in §4.4.

Obligations we discharge: retention of copyright and licence notices for all bundled components,
shipped in `resources/licences/` and surfaced in the application's **About → Licences** dialog.

### 4.2 Primary components

| Component | Version | Licence | Role |
|---|---|---|---|
| **MarkItDown** | pinned at build | **MIT** © Microsoft Corporation | Core conversion library |
| **RapidOCR** | pinned at build | **Apache-2.0** | OCR engine |
| **PP-OCR models** (detection, recognition, classification) | pinned | **Apache-2.0** | OCR model weights, pre-bundled |
| **Table-structure model** | pinned | **Apache-2.0** | Image-table → Markdown table |
| **Python** | 3.12.x | **PSF License** | Runtime, redistributed |
| **Tcl/Tk** (via Tkinter) | bundled with Python | **BSD-style (Tcl/Tk licence)** | GUI toolkit |

### 4.3 Dependency inventory

Expected licences below. **All are verified automatically at build time** by SBOM generation
(§10.3); the generated CycloneDX SBOM, not this table, is the authoritative record supplied to
compliance.

| Package | Expected licence | Purpose |
|---|---|---|
| beautifulsoup4 | MIT | HTML parsing |
| markdownify | MIT | HTML → Markdown |
| charset-normalizer | MIT | Encoding detection |
| defusedxml | PSF-2.0 | **Hardened XML parsing (see §11)** |
| magika | Apache-2.0 | File-type detection |
| pdfminer.six | MIT | PDF text extraction |
| pdfplumber | MIT | PDF text/layout/regions |
| mammoth | BSD-2-Clause | DOCX conversion |
| lxml | BSD-3-Clause | XML/HTML processing |
| python-pptx | MIT | PPTX parsing |
| pandas | BSD-3-Clause | Spreadsheet tabulation |
| openpyxl | MIT | XLSX reading |
| xlrd | BSD-3-Clause | Legacy XLS reading |
| olefile | BSD-2-Clause | Outlook `.msg` parsing |
| pypdfium2 | Apache-2.0 / BSD-3-Clause | PDF page rasterisation |
| PDFium (bundled in above) | BSD-3-Clause | Rendering engine |
| onnxruntime | MIT | ML inference (Magika + OCR) |
| opencv-python | Apache-2.0 | Image pre-processing |
| Pillow | MIT-CMU (HPND) | Image handling |
| numpy | BSD-3-Clause | Numerics |
| shapely | BSD-3-Clause | OCR geometry |
| pyclipper | MIT (Clipper: Boost Software License) | OCR polygon clipping |
| PyYAML | MIT | OCR configuration |
| omegaconf | BSD-3-Clause | OCR configuration |
| tqdm | MPL-2.0 / MIT dual | Progress (library-internal) |
| colorlog, six | MIT | Utility |
| requests | Apache-2.0 | Present as a transitive dependency; **neutralised, see §5.4** |

### 4.4 Two items reviewers should expect to see raised

**PyInstaller — GPL-2.0 *with* the bootloader exception.** PyInstaller is a *build tool*; it is not
redistributed as part of the product. The only PyInstaller-authored code that ships inside our
executable is the bootloader, which carries an explicit exception permitting distribution of
applications under any licence, including proprietary and closed-source. This is the standard,
intended, and widely-relied-upon use of the tool. **No copyleft obligation attaches to our
application code.**

**tqdm — dual MPL-2.0 / MIT.** MPL-2.0 is *file-level* weak copyleft: obligations attach only to
modified MPL files. We redistribute tqdm unmodified, so the sole obligation is notice retention,
which we satisfy. It may alternatively be taken under MIT.

*(For completeness: Inno Setup, used to build the installer, is under a modified-BSD licence and
likewise is a build tool, not a redistributed component.)*

### 4.5 Licences explicitly avoided

**PyMuPDF / `fitz` is prohibited in this project.** It is the most common PDF-rasterisation library
and is licensed **AGPL-3.0**, which imposes source-disclosure obligations incompatible with
distributing an internal corporate application. `pypdfium2` (Apache-2.0/BSD-3) is used instead.
Likewise **Surya OCR** (GPL-3.0 with a separate commercial licence) was evaluated and rejected on
licensing grounds despite strong technical performance.

---

## 5. How fully-local operation is achieved (Requirement A1)

Four independent, individually-verifiable controls. Any one alone would be a meaningful measure;
together they mean no single failure or oversight results in network activity.

### 5.1 Control 1 — Converter registry pruning

MarkItDown normally auto-registers all 20 of its converters, including the six network-capable ones
listed in §2.3. Our engine **does not call the default registration path**. `engine/registry.py`
constructs a `MarkItDown` instance with `enable_builtins=False` and explicitly registers only the
approved offline converters, by name, from a hard-coded allow-list.

*Consequence:* even if a network-capable converter's code were present, it could never be selected
to handle a file.

### 5.2 Control 2 — Code excluded from the package

The PyInstaller specification lists the modules backing the excluded converters — the YouTube,
Wikipedia, Bing, and both Azure converters — plus the `azure-*` and `youtube-transcript-api`
distributions, as **explicit build exclusions**. They are not installed into the build environment
and are not present in the shipped package.

*Consequence:* the capability does not exist on disk. This is verifiable by inspecting the
installed application directory.

### 5.3 Control 3 — Runtime egress block

At process start, before any converter is constructed, `engine/egress_guard.py` installs a
process-wide guard at the Python socket layer that causes any attempt to open an outbound
connection to raise an exception. It is installed unconditionally and there is no user-accessible
setting to disable it.

*Consequence:* a network call from any component — including one introduced by a future dependency
update — fails immediately and loudly rather than silently succeeding.

### 5.4 Control 4 — All models pre-bundled at build time

RapidOCR, by default, **downloads its model files from the internet on first use**. This is
incompatible with A1 and is called out here deliberately rather than left for a reviewer to
discover.

Our mitigation: the models are downloaded **once, at build time, on the build machine**, verified
against pinned SHA-256 hashes, embedded in `resources/models/`, and the OCR engine is configured
with absolute local paths to them. The download code path is never reachable at runtime, and
Control 3 would block it if it were.

The same principle applies to Magika, whose model ships inside its own package.

### 5.5 Verification evidence

- **Static:** directory listing of the installed application showing the absence of excluded modules.
- **Dynamic:** a full conversion run over the complete test corpus, with OCR enabled, captured
  under Wireshark and Sysinternals TCPView, evidencing **zero outbound connections**.
- **Negative test:** an automated test asserting that a deliberate outbound connection attempt
  from within the application process raises.

All three are included in the compliance pack.

---

## 6. How no-duplication and no-retention are achieved (Requirement A2)

### 6.1 Data flow

```
User file (read-only)  →  memory  →  Markdown  →  user-selected output folder
```

There is no other destination. The application never writes into its own installation directory,
never writes to a shared or network location, and never transmits data.

### 6.2 Specific guarantees

| Guarantee | Implementation |
|---|---|
| **Source files are never modified** | Opened read-only. No write handle is ever obtained on an input file. |
| **Source files are never copied** | Content is streamed into memory. No copy is made to any staging area. |
| **No content cache** | Converted Markdown exists in memory and in the output file only. Nothing is written to `%APPDATA%`, `%TEMP%` or the install directory for caching purposes. |
| **No recent-files list** | Explicitly not implemented. The persisted settings file stores only window geometry, OCR mode, and the last output folder path — see §6.4. |
| **No thumbnails or previews on disk** | The preview pane renders from memory. |
| **Install directory unchanged by use** | Nothing in the application writes to its own directory. Verified by SHA-256 manifest comparison before and after heavy use. |
| **No crash dumps containing document data** | Faulthandler and crash-dump generation disabled in the packaged build. |

### 6.3 Temporary file handling

Three operations cannot be performed purely in memory: ZIP recursion, some `.msg` extraction paths,
and OCR page rasterisation for very large PDFs where holding all page images in memory is
impractical.

For these:

- A single temp directory is created per conversion run beneath the user's own `%TEMP%`, with a
  randomised name and default per-user ACLs.
- It is removed in a `finally` block, so teardown occurs on success, on handled error, and on
  unhandled exception alike.
- A process-exit handler and a startup sweep remove any directory orphaned by a hard kill
  (task-manager termination, power loss).
- Files within are overwritten-on-close where the platform permits.
- **No temporary file is ever created outside this directory**, and none is created in the
  installation directory or the output directory.

### 6.4 The settings file

`%APPDATA%\MarkItDownGUI\settings.json` persists exactly: window size and position, OCR
enabled/mode/marking flags, and the output folder path. **It contains no input file names, no input
paths, and no document content.** The output folder path is a directory the user deliberately
chose; it is stored so they need not re-select it each session, and it can be cleared from the UI.

### 6.4a Exported image files

When image export is enabled (§2.5), image files are written **into a sidecar folder inside the
output folder the user selected, and nowhere else**. This is the same category as §6.5 below —
source content reaching the user's chosen destination by their explicit instruction — but it is
called out separately because it is more visible and a reviewer will notice it.

Specifically, and asserted by test:

- images are written only beneath `<output folder>/<document>_images/`;
- nothing is written to the input folder, the installation directory, `%APPDATA%`, or `%TEMP%`
  beyond the existing per-run scratch space;
- the feature is **off by default** and does nothing unless the user selects it;
- image filenames and paths are never logged, as with every other file identity (§7).

### 6.5 A note on embedded images in output

Where a source document contains embedded images, MarkItDown may render them into the Markdown as
base64-encoded data. That content therefore exists in the **output file**, in the folder the user
chose. This is intended behaviour and is not retention by the application — but it is stated here
so the data-handling picture is complete. A setting allows images to be replaced with placeholders
where a smaller, text-only output is preferred.

---

## 7. How the no-logging requirement is achieved (Requirement A3)

### 7.1 Policy

**No file name, file path, or document content is written to any log, ever — regardless of log
level, and regardless of whether logging is enabled.**

### 7.2 Implementation

- Logging is **off by default**. The application produces no log file unless a user explicitly
  enables diagnostics in settings.
- When enabled, all records pass through the sanitising filter in `engine/safelog.py`, which
  rejects or redacts any record containing path-like or filename-like content before it reaches a
  handler.
- Errors are reported to the user **in the GUI**, where naming the failing file is necessary and
  appropriate. That information is presented on screen; it is not persisted.
- Exception tracebacks are scrubbed of file-path arguments before being surfaced or written.
- Third-party library logging is captured and routed through the same filter, so a chatty
  dependency cannot bypass the policy.
- Log files, when enabled, are size-capped, rotated, and written only beneath `%APPDATA%`.

### 7.3 Enforcement

An automated test converts the full test corpus — using files with deliberately distinctive names
and content — with diagnostics forced on at maximum verbosity, then asserts that **no log record
contains any of those names, paths, or content strings**. This test is part of the build; failure
blocks the release.

---

## 8. Application design

### 8.1 Window layout

```
┌──────────────────────────────────────────────────────────────────────┐
│  MarkItDown GUI                                      [_] [□] [X]     │
├───────────────────────────┬──────────────────────────────────────────┤
│  INPUT FILES              │  MARKDOWN PREVIEW                        │
│                           │                                          │
│  11 files will be converted ·      │  │ # Quarterly Report            │
│  2 will be skipped (unsupported)   │  │                               │
│  ┌──────────────────┬───────────┐  │  │ ## Summary                    │
│  │ report.pdf       │ Converted │  │  │ …                             │
│  │ deck.pptx        │ Converting│  │  │                               │
│  │ notes.docx       │ Pending   │  │  │                               │
│  │ locked.pdf       │ Failed —  │  │  │                               │
│  │ recording.wav    │ Skipped — │  │  │                               │
│  └──────────────────┴───────────┘  │  └───────────────────────────────┘
│  [Add files…][Add folder…][Remove][Clear]  [ Open output folder ]     │
│  ☑ Include sub-folders             │                                  │
├────────────────────────────────────┴──────────────────────────────────┤
│  Output folder:  D:\Converted…                          [ Change… ]   │
│  ☑ Enable OCR (for scanned documents and images)                      │
│      Mode: ( • ) Auto — OCR only what has no text layer (recommended) │
│            (   ) Force — OCR every page, ignoring the text layer      │
│      ☑ Recognise tables in images  ☑ Mark OCR content  ☐ Keep images  │
│      If a file already exists: [ rename ▾ ]                           │
│                        ┌──────────────┐                               │
│                        │   CONVERT →  │                               │
│                        └──────────────┘                               │
├───────────────────────────────────────────────────────────────────────┤
│  Estimated conversion time: about 4 minutes for 12 files (86 pages,   │
│  31 needing OCR)                                                      │
│  [██████████░░░░░░░░░░░░]   deck.pptx — page 12 of 48                 │
│  [████████░░░░░░░░░░░░░░]   2 of 12 files                             │
│                                                    [ Cancel ]         │
└───────────────────────────────────────────────────────────────────────┘
```

**Drag-and-drop is not implemented.** Tkinter has no native drag-and-drop; supporting it requires
`tkinterdnd2`, which bundles its own Tcl extension binary and would add a third-party component
to the SBOM plus a packaging complication. Files and folders are added through the **Add files…**
and **Add folder…** buttons instead. This can be revisited if it proves a real friction point.

### 8.1a Pre-conversion transparency

Before anything is converted, the user is told what will happen:

* **What will and will not convert.** A selected folder is scanned and *every* file is listed —
  convertible ones as `Pending`, the rest as `Skipped` with the reason (`Audio files are not
  supported.`, `.vsdx is not a supported file type.`, `The file is empty.`). Unsupported files are
  shown rather than silently omitted, so a folder that half-converts holds no surprises.
* **How long it will take.** An estimate is displayed as soon as files are added and recalculated
  whenever an option changes. Because OCR dominates runtime and only inspection reveals whether a
  page needs it, PDFs are **sampled** — up to five pages spread through the document — and the
  result extrapolated. Sampling costs a fraction of a second and turns a guess into a reasonable
  prediction. Estimation runs on a background thread so a large folder never freezes the window.

Estimates are phrased approximately ("about 4 minutes") because they are predictions, not
promises, and are superseded by measured progress once a run begins.

### 8.2 Progress bars

Two bars, stacked along the bottom of the window. Reports:

- **Determinate page-level progress** within the current document — page *n* of *N* — since page
  count is known ahead of time for PDF, PPTX and DOCX. For formats without a meaningful page
  concept, progress falls back to stage-level (parse → convert → OCR → write).
- **A second bar for batch position** — file *i* of *j* — shown only when more than one file is
  queued, so single-file conversion is not cluttered by a bar that would only ever read 0% or
  100%.
- **Remaining-time estimate**, derived from a rolling average of completed pages. Shown only once
  enough pages have completed for the estimate to be meaningful, so it does not display a wild
  figure at the start of a long OCR job.
- **A working Cancel**, which stops at the next page boundary and tears down the temp directory.

**Queued, independent conversion.** Each file is converted and **written to the output folder as
it completes**, in queue order, rather than being buffered until the batch finishes. A
cancellation therefore discards only the file in progress and those not yet started: every
completed output is already on disk and is kept. Remaining files are marked `Cancelled` in the
queue so it is clear what was and was not done. A single file failing never aborts the batch.

Conversion runs on a worker thread with OCR dispatched to a process pool; the UI thread is never
blocked and the window remains responsive and movable throughout.

### 8.3 UI locking during processing

On **Convert**, the interface enters a locked state. The following become disabled and visibly
greyed:

- Convert button
- File input — Add files, Add folder, Remove, Clear, Include sub-folders
- Output folder — path display and Change
- OCR controls — enable checkbox, Auto/Force mode, table recognition, marking, keep-images
- Collision policy selector

The following remain **active**: Cancel, the preview pane (scrollable, and updating live as each
file completes), window move/resize/minimise, and the queue list in read-only form so per-file
status can be watched.

The lock is released when the run completes, fails, or is cancelled. It is implemented as a single
explicit state machine in `gui/state.py` with states `IDLE → RUNNING → CANCELLING → IDLE`, rather
than as scattered per-widget enable/disable calls, so that no control can be missed and no error
path can leave the UI stuck. Closing the window during a run prompts for confirmation and performs
a clean cancel.

### 8.4 Error presentation

Failures are typed and reported per file, in the queue and in a detail panel, in plain language:
unsupported format; password-protected; corrupt or unreadable; PDF has no extractable text and OCR
is disabled; output folder not writable; out of memory on a very large file. A failure of one file
never aborts the batch.

---

## 9. Processing pipeline

### 9.1 Standard conversion

```
1. Identify type   — Magika content-based detection, extension as fallback
2. Select converter — from the pruned allow-list (§5.1); reject if unsupported
3. Convert          — MarkItDown, in memory
4. OCR augmentation — if enabled (§9.2)
5. Post-process     — normalise headings/whitespace; apply image policy
6. Write            — <name>.md to the output folder, per collision policy
7. Tear down        — delete the per-run temp directory (§6.3)
```

### 9.2 OCR augmentation

OCR is **purely additive**: it never replaces or degrades MarkItDown output.

**Auto mode** — decided per page (PDF) or per embedded image (all other formats):

| Text-layer coverage | Action |
|---|---|
| High | MarkItDown text is authoritative. OCR runs **only on image regions** within the page. Nothing overlaps, so no deduplication is required. |
| Low / none | Page is a scan. Full-page OCR. |
| Mixed | Both, with a similarity check discarding any OCR line duplicating existing text. |

**Force mode** — every page is fully OCR'd regardless of text layer, with duplicate suppression
against the extracted text. This exists for documents carrying a broken or corrupted text layer,
where extraction technically succeeds but yields unusable output.

For DOCX, PPTX, XLSX, EPub and HTML, no coverage analysis is needed: MarkItDown already emits each
embedded image as an image reference, so each is OCR'd and its result injected immediately after
that reference. Placement is therefore correct by construction, and one implementation serves every
container format.

**Table-structure recognition** runs on image regions identified as tabular, producing genuine
Markdown tables from images of tables — the single highest-value case for downstream AI ingestion,
since tables are where document conversion most commonly fails.

**Marking.** When enabled (default), OCR-derived content is delimited so its provenance is
unambiguous:

```markdown
<!-- ocr:begin page=4 figure=1 -->
> **[Figure — OCR extracted text]**
>
> Customer Request · Validate Input · Approved? · Yes · No
<!-- ocr:end -->
```

This matters because OCR has a real error rate on poor scans; readers and downstream tools should
be able to distinguish extracted text from recognised text.

### 9.3 What OCR does not do

OCR recovers **text**, and (for tables) **tabular structure**. It does not recover **diagram
semantics** — the relationships expressed by arrows, containment and branching in a flowchart or
org chart. Those labels are extracted; the connections between them are not.

This is a deliberate limitation, not a shortfall. Reconstructing diagram structure would require a
vision-language model, which would be several gigabytes, slow on CPU, and — critically — would
*infer* relationships that may not exist. **This product contains no generative model and infers
nothing. Every character in the output originates in the source document.** For a document
conversion tool feeding an AI pipeline, that guarantee is worth more than the missing structure.

---

## 10. Packaging, installation and build

### 10.1 Packaging

**PyInstaller, one-folder mode.** One-folder is chosen over one-file deliberately: one-file mode
unpacks the entire application into `%TEMP%` on every launch, which is slow, leaves transient
files on disk, and is a well-known trigger for application-control and endpoint-detection
heuristics. One-folder avoids all three. The user still receives a single installer executable.

### 10.2 Installer

**Inno Setup 6**, configured for per-user installation:

| Property | Value |
|---|---|
| Privileges | `PrivilegesRequired=lowest` — **no administrator rights** |
| Install location | `%LOCALAPPDATA%\Programs\MarkItDownGUI\` |
| Registry | Uninstall entry under `HKCU` only |
| Shortcuts | User's own Start Menu; optional desktop shortcut |
| System changes | **None.** No service, driver, scheduled task, shell extension, file association or `PATH` modification |
| Uninstall | Removes the application directory and `HKCU` entry; offers removal of `%APPDATA%\MarkItDownGUI\` |
| Size | ~450–750 MB installed |

File associations and shell integration are deliberately omitted to keep the system footprint —
and therefore the review surface — minimal.

### 10.3 Build process

Reproducible and auditable:

1. Clean Python 3.12 virtual environment.
2. Dependencies installed from a **hash-pinned lockfile**. No unpinned or floating versions.
3. OCR models fetched once, hash-verified against pinned SHA-256 values, embedded (§5.4).
4. Automated test suite run — including the no-logging test (§7.3) and the egress test (§5.5).
5. PyInstaller build with the explicit exclusion list (§5.2).
6. **CycloneDX SBOM generated** — every transitive dependency with version, licence and source.
7. Licence texts collected into `resources/licences/`.
8. Inno Setup packaging.
9. SHA-256 of the released installer recorded and published with the release.

Build instructions are documented sufficiently for an independent party to reproduce the artefact.

---

## 11. Security considerations

**Untrusted input.** All input is treated as potentially hostile — a user may convert a document
received externally.

| Threat | Mitigation |
|---|---|
| XML external entity (XXE) attacks | `defusedxml` used for XML parsing; external entity resolution disabled |
| Zip bombs / nested archives | Extraction depth, member count, and total-size caps enforced |
| Malformed PDFs triggering parser faults | Parsing exceptions caught per file; the batch continues |
| Resource exhaustion on huge files | Page and memory ceilings, with user warning and clean cancellation |
| Path traversal via archive member names | Member paths sanitised; extraction confined to the per-run temp directory |
| Path traversal via image part names when exporting (§2.5) | Output filenames are **generated**, never derived from document content; the sidecar folder name is sanitised. Asserted by test with a crafted DOCX. |
| Macro / active content in Office files | Never executed. Office files are read as ZIP/XML data; no Office automation, no COM, no macro interpreter is involved |

**Attack surface.** The application listens on no port, opens no socket, exposes no IPC endpoint,
and has no update mechanism. Its only inputs are files the user explicitly selects.

---

## 12. Risks and limitations

### 12.1 Deployment risks

| Risk | Status |
|---|---|
| **Unsigned executable** may be blocked by AppLocker/WDAC/SmartScreen or flagged by EDR. PyInstaller output is a known source of antivirus false positives. | **Open.** Code signing / allow-listing under discussion with security. Primary deployment risk. |
| Hash-based allow-listing would require re-approval on every rebuild | Mitigated by planning few, well-tested releases |
| Install size (~450–750 MB) may strain the deployment channel | Reducible by ~200 MB by substituting extension-based type detection for Magika, if required |

### 12.2 Functional limitations — stated plainly

- **Diagram structure is not recovered** (§9.3). Labels yes; relationships no.
- **SmartArt** in PowerPoint is not extracted by the upstream library.
- **Visio (`.vsdx`)** is not supported in any form.
- **Complex PDF layouts** — multi-column text, nested tables — convert imperfectly. This is
  inherent to text-layer extraction.
- **OCR accuracy varies** with scan quality. Poor scans produce errors; marking (§9.2) exists so
  these are identifiable.
- **OCR is slow** — roughly 0.5–2 seconds per page per core. A 500-page scanned PDF takes several
  minutes. This is inherent to CPU-based OCR.
- **Audio files are not supported** (§2.4).
- **Images yield OCR text and tables**, not EXIF metadata (§2.4) and not descriptions of their
  visual content.
- **Password-protected files** cannot be converted; this is detected and reported clearly.
- **Markdown is a lossy target.** Precise formatting, embedded objects and layout are not preserved.

---

## 13. Support and maintenance

- **Vulnerability response.** The pinned dependency set is periodically checked against advisory
  databases. A vulnerability in a bundled component is assessed for reachability in this
  application, and where warranted a patched release is built, tested and reissued through the
  same approval route.
- **Versioning.** Semantic versioning. Each release carries its SBOM and installer SHA-256.
- **No auto-update.** Updates are deliberately manual and deployed through the approved channel;
  the application never contacts an update server (A1).

---

## 14. Compliance requirement traceability

| Requirement | Where addressed | Evidence supplied |
|---|---|---|
| A1 · No internet use | §5 (four controls) | Packet capture; directory listing; automated egress test |
| A2 · No file transfer, copying or retention | §6 | Data-flow diagram; install-directory hash manifest; temp-file teardown tests |
| A3 · No logging of file details | §7 | Logging policy; automated corpus-based log-scan test |
| A4 · Non-admin, single-package install | §10 | Installer configuration; clean-machine install report |
| Licence compliance | §4 | CycloneDX SBOM; collected licence texts; §4.4 analysis |
| Malicious-input resilience | §11 | Threat model; hostile-input corpus results |
| Build integrity | §10.3 | Lockfile; build instructions; release hashes |

---

*End of specification. Companion documents: `README.md` (developer overview and the reasoning
behind the main design decisions), `compliance/COMPLIANCE_PACK.md` (the review pack), and
`USER_GUIDE.md`.*
