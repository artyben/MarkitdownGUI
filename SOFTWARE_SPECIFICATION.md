# MarkItDown GUI — Software Specification

**Document version:** 2.3 · **Date:** 3 November 2026 · **Product version:** 0.4.2

This document describes what the software does, how it is built, and how it satisfies the
operating constraints set for it. Sections 1 to 8 describe the product. Section 9 states each
operating constraint, the mechanism that satisfies it, and the test that verifies it.

Per-requirement evidence, generated from the test suite, is in `docs/TRACEABILITY.md`. The review
pack for security and compliance assessment is `compliance/COMPLIANCE_PACK.md`.

---

## 1. Product overview

MarkItDown GUI is a Windows desktop application that converts business documents into Markdown for
ingestion by AI tooling. It is a graphical wrapper around MarkItDown, an open-source
document-conversion library published by Microsoft under the MIT licence, extended with an offline
OCR capability for scanned documents and images.

Corporate AI tooling handles large and complex documents poorly, particularly PDFs. MarkItDown
addresses this, but upstream it is a command-line tool distributed as source, which cannot be
deployed to a general user base under restrictive environment policies. This product packages
equivalent functionality as an installable, offline desktop application.

**Users:** general business users. No technical knowledge is assumed.

**Operating constraints.** The product was specified to satisfy four constraints, which determined
the design throughout and are evidenced in §9:

| | Constraint |
|---|---|
| **A1** | Fully local operation. No network communication of any kind. |
| **A2** | No transfer, duplication or retention of user file content. |
| **A3** | No logging of file names, paths or content. |
| **A4** | Standalone, single-package installation without administrator rights. |

---

## 2. Functional scope

### 2.1 Supported input formats

| Category | Extensions | Handling |
|---|---|---|
| PDF | `.pdf` | Text-layer extraction; OCR for scanned pages and embedded images |
| Word | `.docx` | Text, headings, lists, tables; embedded images via OCR |
| PowerPoint | `.pptx` | Slide text, grouped shapes, charts as data tables, speaker notes; images via OCR |
| Excel | `.xlsx`, `.xls` | All sheets as Markdown tables |
| Outlook message | `.msg` | Headers and body |
| EPub | `.epub` | Chapter text |
| Web/markup | `.html`, `.htm`, `.xml`, `.rss` | Converted to Markdown |
| Notebook | `.ipynb` | Cells and outputs |
| Tabular / text | `.csv`, `.json`, `.txt`, `.md` | Direct conversion |
| Archive | `.zip` | Recursed; each supported member converted |
| Images | `.png`, `.jpg`, `.jpeg`, `.tiff`, `.bmp`, `.gif` | OCR text and table recognition (§2.4) |

### 2.2 Output

One Markdown file per input, named `<originalfilename>.md`, written to a user-selected output
folder. A collision policy (prompt / overwrite / auto-rename) is applied when a file of that name
already exists.

Optionally, a sidecar folder `<originalfilename>_images/` beside it, containing the document's
figures as image files with references inserted at the corresponding points in the Markdown. This
is off by default and is described in §2.5.

### 2.3 Excluded functionality

The following upstream capabilities are removed from the build because they conflict with
constraint A1 or A2. They are not disabled by configuration; the code is absent from the
distributed package (§9.1.2).

| Removed | Reason |
|---|---|
| YouTube transcript converter | Retrieves content from `youtube.com` |
| Wikipedia converter | Retrieves content from `wikipedia.org` |
| Bing search-results converter | Retrieves content from `bing.com` |
| Azure Document Intelligence converter | Uploads the user's document to a Microsoft Azure endpoint |
| Azure Content Understanding converter | Uploads the user's document to a Microsoft Azure endpoint |
| LLM image captioning | Transmits images to an external OpenAI-compatible API |
| Audio files (all handling) | See §2.4 |
| EXIF metadata extraction | See §2.4 |

### 2.4 Scope decision: EXIF metadata and audio files

Recorded 4 August 2026, during Phase 1 build verification. This supersedes the original scope,
which listed image and audio metadata as supported.

**Finding.** MarkItDown does not extract EXIF metadata itself. Both its image and audio converters
delegate to ExifTool, an external binary invoked as a subprocess. Where no ExifTool path is
supplied, the metadata call returns empty and the converter yields an essentially empty document.
Audio transcription is separately unavailable (§2.3). An audio converter with neither capability
would produce empty output while appearing to succeed.

**Decision.** ExifTool is not bundled, and audio files are not supported. Three reasons:

1. **Licensing.** ExifTool is distributed under the Perl licence — Artistic or GPL-1.0+. Bundling
   it would introduce the only copyleft component in the product and change the licence position
   established in §6.
2. **Security.** It is an external native binary and a large Perl codebase with a documented
   history of remote-code-execution vulnerabilities; upstream MarkItDown checks the installed
   version against CVE-2021-22204. Shipping it would add to the attack surface for limited benefit.
3. **Value.** For preparing documents for AI ingestion, EXIF metadata (camera model, GPS,
   timestamps) has low value, whereas OCR extracts the content of the image itself.

**Effect on users:** images gain OCR text and table extraction but do not report camera metadata.
Audio files are reported as an unsupported format with a clear message rather than producing an
empty file. Verified by `tests/test_conversion.py::test_audio_is_reported_as_unsupported`.

### 2.5 Image export

Added in 0.2.0. Images are handled in one of three mutually exclusive modes, chosen in the
interface:

| Mode | Behaviour |
|---|---|
| Replace with a placeholder *(default)* | Payloads are read, so they can be recognised, then dropped, leaving a short marker. Smallest output. |
| Keep inline in the Markdown | Image data remains in the `.md`. Faithful but large: a deck of screenshots can reach tens of MB. A PDF's figures are areas of a page rather than embedded data, so they are cropped and carried in the same way. |
| Export to a folder alongside | Images are written to `<name>_images/` beside the Markdown and referenced from it. |

Two sub-options apply to export only, both off by default:

- **Also export whole scanned pages as images.** A full-page image for each scanned page. Off by
  default because a 500-page scan produces roughly 1.5 GB. Where a page is exported its individual
  regions are not, because a scanned page is itself the figure and exporting both would write the
  same content twice.
- **Also detect and export vector diagrams (experimental).** See §2.5.2.

#### 2.5.1 Purpose

§4.3 records that diagram structure cannot be recovered without a generative model that would
infer relationships. Exporting the figure as an image avoids that problem: the diagram is passed
through intact and a multimodal tool can read it directly. Nothing is inferred and nothing is
generated, so the guarantee in §4.3 is unaffected.

The image reference and the OCR text block are complementary and both are emitted. The text makes
the figure searchable for a text-only pipeline; the file allows a multimodal one to read it.

#### 2.5.2 Sources, and how figures are obtained

| Source | Method |
|---|---|
| Embedded pictures in DOCX, PPTX, XLSX, EPub, HTML | Original bytes written unchanged, preserving format. Re-encoding a JPEG as PNG would be lossy and larger. |
| Figure regions in PDFs | The page is rendered and the figure's area cropped from it. |
| Standalone image files | The source file's own bytes. |
| Vector diagrams *(experimental)* | Clusters of vector primitives, cropped from the rendered page. |

PDF figures are cropped from the rendered page rather than extracted as embedded objects. The crop
reproduces what a reader sees, with correct scale, rotation, clipping and any overlaid annotation,
and it reuses the render already performed for OCR. Extracting the original object is more faithful
in resolution but requires handling colour spaces, stencil masks and CMYK, and frequently yields
tiles rather than a recognisable figure. The trade-off is that a high-resolution photograph is
captured at the 300 dpi render rather than natively, which is acceptable for AI ingestion rather
than archival reproduction.

Vector diagram detection is experimental because `page.images` finds only raster objects — a
flowchart exported from PowerPoint contains none — so regions are inferred by clustering the page's
rectangles, lines and curves. Page borders, table rules and header underlines can produce false
positives, which is why the option is off by default and labelled experimental in the interface.

#### 2.5.3 Constraints on what is written

- Filenames are generated (`p004-fig01.png`, `img007.jpg`) and never derived from names inside the
  document. A crafted DOCX can contain an image part called `../../../evil.png`; generating names
  removes that path-traversal class rather than attempting to sanitise it. The sidecar folder name
  is derived from the document's filename and is sanitised for the same reason.
- Identical images are written once and referenced many times, so a logo repeated across fifty
  slides produces one file.
- A figure found by more than one detector is written once. A figure drawn partly as a raster
  image and partly as vector rules is detected twice, the vector bound usually enclosing the
  raster one together with the caption. Where two regions overlap substantially the larger is
  kept. Content hashing cannot detect this, because the two crops differ.
- **A candidate that is not a figure is rejected.** Vector clustering finds shapes, and a page's
  prose and its tables are surrounded by shapes too. A candidate coinciding with a table already
  extracted from the text layer is dropped, since the table has been captured exactly rather than
  by recognition; and a candidate whose area is largely covered by the page's own words is prose
  rather than a figure. Measured against real engineering documents, flowcharts and line drawings
  sit between 0% and 16% text coverage, tables between 15% and 41%, and a two-column block of body
  text reached 53%.
- **A caption found on the figure is appended to its filename**, so that
  `p003-fig01-1-13-hand-rule.png` can be recognised in a folder and named in a request to another
  tool. The generated part of the name carries the identity and owes nothing to the document, and
  the caption is reduced to lowercase letters and digits and can only ever be a suffix, so a
  crafted caption cannot change where a file is written.
- Undersized and near-uniform images are skipped: bullets, rules and spacer graphics.
- A per-document cap limits pathological files.
- The folder is created only if an image is actually written, so documents without figures leave no
  empty directories.
- References are relative and URL-encoded, so the Markdown and its images work as a pair wherever
  they are moved, including with spaces in the document name.

All writing is confined to `engine/images.py`, the only module in the application that writes image
data, so the set of locations that can receive document content is established by reading one file.

Verified by 35 tests in `tests/test_image_export.py`; see requirements F3.1 to F3.4 in
`docs/TRACEABILITY.md`.

---

## 3. Application design

### 3.1 Window layout

```
┌───────────────────────────────────────────────────────────────────────┐
│  MarkItDown GUI                                   [_] [□] [X]         │
├───────────────────────────┬───────────────────────────────────────────┤
│  INPUT FILES              │  MARKDOWN PREVIEW                         │
│                           │                                           │
│  11 files will be converted ·      │  │ # Quarterly Report            │
│  2 will be skipped (unsupported)   │  │                               │
│  ┌──────────────────┬───────────┐  │  │ ## Summary                    │
│  │ report.pdf       │ Converted │  │  │ …                             │
│  │ deck.pptx        │ Converting│  │  │                               │
│  │ notes.docx       │ Pending   │  │  │                               │
│  │ locked.pdf       │ Failed —  │  │  │                               │
│  │ recording.wav    │ Skipped — │  │  │                               │
│  └──────────────────┴───────────┘  │  └───────────────────────────────┘
│  [Add files…][Add folder…][Remove][Clear]  [ Copy folder path ]       │
│  ☑ Include sub-folders             │                                  │
├────────────────────────────────────┴──────────────────────────────────┤
│  Output folder:  D:\Converted…                          [ Change… ]   │
│  ☑ Enable OCR (for scanned documents and images)                      │
│      Mode: ( • ) Auto — OCR only what has no text layer (recommended) │
│            (   ) Force — OCR every page, ignoring the text layer      │
│      ☑ Recognise tables in images  ☑ Mark OCR content  ☐ Keep images  │
│      If a file already exists: [ rename ▾ ]                           │
│          ┌────────────────┐  ┌──────────────┐                         │
│          │  Analyse first │  │   CONVERT →  │                         │
│          └────────────────┘  └──────────────┘                         │
├───────────────────────────────────────────────────────────────────────┤
│  ANALYSIS   (appears only after Analyse; dismissible)                 │
│  Analysis of 8 documents · 480 of 5,168 pages examined                │
│    !!  About 7% of pages have little or no text layer — roughly 360   │
│        of 5,168. Converting without recognition would lose them, and  │
│        the output would not look incomplete.                          │
│    ·   36 ruled tables found in the pages examined.                   │
│    ·   The document numbers its sections — roughly 312 of them.       │
│  Recommended:  recognition auto · tables · page markers · headings    │
│  Estimated:    about 1 hour as recommended, about 30 minutes as       │
│                currently set                                          │
│  [ Apply recommendation ]  [ Dismiss ]                                │
├───────────────────────────────────────────────────────────────────────┤
│  Estimated conversion time: about 4 minutes for 12 files (86 pages,   │
│  31 needing OCR)                                                      │
│  [██████████░░░░░░░░░░░░]   deck.pptx — page 12 of 48                 │
│  [████████░░░░░░░░░░░░░░]   2 of 12 files                             │
│                                                    [ Cancel ]         │
└───────────────────────────────────────────────────────────────────────┘
```

Drag-and-drop is not implemented. Tkinter has no native drag-and-drop; supporting it requires
`tkinterdnd2`, which bundles its own Tcl extension binary and would add a third-party component to
the SBOM as well as a packaging step. Files and folders are added through the **Add files…** and
**Add folder…** buttons. This can be revisited if it proves a friction point in use.

### 3.2 Pre-conversion transparency

Before anything is converted, the user is shown what will happen.

**What will and will not convert.** A selected folder is scanned and every file is listed:
convertible ones as `Pending`, the rest as `Skipped` with the reason (`Audio files are not
supported.`, `.vsdx is not a supported file type.`, `The file is empty.`). Unsupported files are
shown rather than omitted, so the outcome of a partially convertible folder is known in advance.

**How long it will take.** An estimate is displayed as soon as files are added and recalculated
whenever an option changes. Because OCR dominates runtime, and only inspection reveals whether a
page needs it, PDFs are sampled — up to five pages spread through the document — and the result
extrapolated. Sampling costs a fraction of a second. Estimation runs on a background thread, so a
large folder does not block the window.

Estimates are phrased approximately ("about 4 minutes") because they are predictions, and are
superseded by measured progress once a run begins.

Verified by twelve tests; see requirement F4.1 in `docs/TRACEABILITY.md`.

### 3.3 Progress reporting

Two bars, stacked along the bottom of the window.

- **Page-level progress within the current document** — page *n* of *N* — since page count is known
  ahead of time for PDF, PPTX and DOCX. For formats without a meaningful page concept, progress
  falls back to stage level (parse → convert → OCR → write).
- **A second bar for batch position** — file *i* of *j* — shown only when more than one file is
  queued, so single-file conversion does not display a bar that would only ever read 0% or 100%.
- **A remaining-time estimate**, derived from a rolling average of completed pages, shown once
  enough pages have completed for it to be meaningful.
- **Cancel**, which stops at the next page boundary and tears down the temporary directory.

**Queued, independent conversion.** Each file is converted and written to the output folder as it
completes, in queue order, rather than being buffered until the batch finishes. A cancellation
therefore discards only the file in progress and those not yet started; every completed output is
already on disk and is kept. Remaining files are marked `Cancelled` in the queue. A single file
failing does not abort the batch.

Conversion runs on a single worker thread, so the UI thread is not blocked and the window remains
responsive throughout. Analysis runs on the same basis, on its own worker.

**Correction, 19 September 2026.** This paragraph previously read "with OCR dispatched to a process
pool". There is no process pool in this software and there never was. The claim was carried over
from an early design note (`OCR_DESIGN.md`) and was not revised when the implementation took a
different route.

The correction is narrower than it looks, because recognition *is* parallel — by the inference
runtime rather than by the application. Measured per phase on one document: text extraction runs on
**1.0 cores**, being pure Python and holding the interpreter lock, while recognition occupies
**5.9 cores**, ONNX Runtime parallelising internally without being asked. Adding an application
level process pool was then measured and rejected: the knee is at two workers for a gain of 1.13x,
because the cores are already in use.

This is the third instance found of documentation describing behaviour the software does not have,
after the two-extraction-path claim and the force-mode table claim, and it is recorded here for the
same reason as those.

Verified by nine tests; see requirements F4.3 and F4.4 in `docs/TRACEABILITY.md`.

### 3.4 Interface locking during processing

On **Convert**, the interface enters a locked state. The following become disabled and visibly
greyed:

- Convert button
- File input — Add files, Add folder, Remove, Clear, Include sub-folders
- Output folder — path display and Change
- OCR controls — enable checkbox, Auto/Force mode, table recognition, marking, keep-images
- Collision policy selector

The following remain active: Cancel, the preview pane (scrollable, and updating as each file
completes), window move, resize and minimise, and the queue list in read-only form so per-file
status can be watched.

The lock is released when the run completes, fails, or is cancelled. It is implemented as a state
machine in `gui/state.py` with states `IDLE → RUNNING → CANCELLING → IDLE`, rather than as
per-widget enable and disable calls at each call site, so no control can be missed and no error
path can leave the interface locked. Closing the window during a run prompts for confirmation and
performs a clean cancel.

Verified by `tests/test_gui.py::test_conversion_locks_the_interface_then_releases_it`.

### 3.5 Error presentation

Failures are typed and reported per file, in the queue and in a detail panel, in plain language:
unsupported format; password-protected; corrupt or unreadable; PDF has no extractable text and OCR
is disabled; output folder not writable; out of memory on a very large file.

Error objects carry two forms of their message: a generic form used wherever the text may reach a
log, and a specific form used for display. This is how a filename can be named on screen without
the same string becoming loggable (§9.3).

Verified by eight tests; see requirement F1.2 in `docs/TRACEABILITY.md`.

---

## 4. Processing pipeline

### 4.1 Standard conversion

```
1. Identify type    — Magika content-based detection, extension as fallback
2. Select converter — from the pruned allow-list (§9.1.1); reject if unsupported
3. Convert          — MarkItDown for every format except PDF; PDFs page by page (§4.1.1)
4. OCR augmentation — if enabled (§4.2)
5. Post-process     — normalise headings and whitespace; apply image policy
6. Write            — <name>.md to the output folder, per collision policy
7. Tear down        — delete the per-run temporary directory (§9.2.3)
```

#### 4.1.1 PDFs, and why they are read page by page

A PDF is read a page at a time for three reasons: recognised content must be interleaved at the
point it belongs, figures must be located, and tables must be extracted as tables rather than
flattened into the surrounding prose. Plain extraction returns a table's cells in reading order
with nothing to record which column a value belonged to, so a score of 90% against one measure and
97% against another arrive as adjacent words in a sentence. For a document destined for an AI
system this is the most damaging loss a converter can inflict, because the reader cannot see that
it has occurred.

Tables ruled in the document's own content are therefore located, converted to Markdown tables,
and emitted in reading order with the prose around them.

Only ruled tables are detected. Detection by column alignment, which finds tables in documents
that draw none of their rules, was measured against real technical manuals and rejected: it shreds
ordinary prose into columns and splits words across cells. Text that has been given a false
structure is worse than text with none. Where a document's tables are unruled they are recovered
instead from the rendered page by recognition (§4.2), where the result is marked as recognised and
can be judged accordingly. A detected region that does not convert to a usable table is emitted as
ordinary text, so a false detection costs nothing.

This route is the same whatever the settings, so a document's tables do not change shape when an
unrelated option is toggled.

Verified by six tests; see requirement F2.4 in `docs/TRACEABILITY.md`.

### 4.2 OCR augmentation

OCR is additive: it adds to the text already extracted from the document and does not replace
it.

**Auto mode** — decided per page (PDF) or per embedded image (all other formats):

| Text-layer coverage | Action |
|---|---|
| High | The page's own text is authoritative. OCR runs only on image regions within the page. Nothing overlaps, so no deduplication is required. |
| Low or none | The page is a scan. Full-page OCR. |
| Mixed | Both, with a similarity check discarding any OCR line duplicating existing text. |

**Force mode** — every page is fully OCR'd regardless of text layer, with duplicate suppression
against the extracted text. This exists for documents carrying a broken or corrupted text layer,
where extraction technically succeeds but yields unusable output.

Table recovery runs on a page's regions in every mode, including force. Whole-page recognition
returns a table's contents as loose text, which loses the column structure that makes a table
worth having, so the region pass still runs and the page pass is suppressed over the area the
table occupies. Suppression is by position rather than by text, because the two passes recognise
different images — the whole page and a crop of it — and differ in their output by a character
here and there.

For DOCX, PPTX, XLSX, EPub and HTML no coverage analysis is needed: MarkItDown already emits each
embedded image as an image reference, so each is OCR'd and its result injected immediately after
that reference. Placement is therefore correct by construction, and one implementation serves every
container format.

**Table-structure recognition** runs on image regions identified as tabular, producing Markdown
tables from images of tables. A result is accepted as a table only when a sufficient proportion of
its cells contain text, because the model imposes a grid on any image containing rectangular
shapes and would otherwise report a flowchart as a sparse table.

**Marking.** When enabled (the default), OCR-derived content is delimited so its provenance is
unambiguous:

```markdown
<!-- ocr:begin page=4 figure=1 -->
> **[Figure — OCR extracted text]**
>
> Customer Request · Validate Input · Approved? · Yes · No
<!-- ocr:end -->
```

OCR has a measurable error rate on poor scans, so readers and downstream tools need to be able to
distinguish extracted text from recognised text.

Verified by fourteen tests; see requirements F2.1 to F2.3 in `docs/TRACEABILITY.md`.

### 4.3 What OCR does not do

OCR recovers text, and for tables tabular structure. It does not recover diagram semantics: the
relationships expressed by arrows, containment and branching in a flowchart or org chart. Those
labels are extracted; the connections between them are not.

This is a design decision. Reconstructing diagram structure would require a vision-language model,
which would be several gigabytes, slow on CPU, and would infer relationships that may not exist in
the source. This product contains no generative model and infers nothing: every character in the
output originates in the source document. Where a diagram must be passed through intact, image
export (§2.5) does so without inference.

---

### 4.4 Preparing output for a retrieval system

A converted document is one Markdown file, which suits a reader. The system it is destined for may
accept only a few files at a time, may not read a folder, and divides what it is given by position
rather than by section. Four settings shape the same conversion to suit it. Each is off by
default, so output is unchanged unless asked for.

| Setting | What it does | Why |
|---|---|---|
| Mark page numbers | Writes `<!-- page 12 -->` where each page begins | A passage recovered from a long document can otherwise not be traced back to a page, which is the first thing a reader asks for. The marker is invisible wherever the Markdown is rendered and adds no words. |
| Infer headings from numbered sections | Promotes `5.3.12.1 Use.` to a heading at a matching depth | PDF records no headings, so converted PDFs are flat and are divided by position. Most technical documents number their sections in the body text, and that numbering survives conversion. |
| Record source and settings at the top | Opens the file with a block naming the source document, its page count and the settings used | A passage lifted out by a retrieval system arrives without context. This gives it something to carry, and tells a reader which parts to treat as recognised. |
| Split into parts | Divides a long document at page boundaries and writes an index | An upload limit is a property of the receiving system, not of the document. Splitting presents the same conversion in a shape it will accept. |

Heading inference is the only one of these that infers anything. It adds heading markers and no
words: no word is added, removed or reordered, and a test holds that to account. It is
nevertheless inference, because a line may be numbered without being a heading, which is why it is
offered as a choice rather than applied by default.

Several short documents can also be combined into one file, each under a heading naming its
source, for the same reason.

Verified by nineteen tests; see requirements F6.1 to F6.5 in `docs/TRACEABILITY.md`.

### 4.5 Reporting content a conversion could not recover

A page whose content is an image yields, when recognition is off, its running header and nothing
else. The conversion succeeds, the output file is written, and it reads as complete. The pages are
simply missing, and nothing says so.

Every page is therefore tested for substance as the document is assembled, and pages producing
none are counted. A page holding a Markdown table is exempt, because a table is content whatever
its word count. The threshold was set by measurement against the evaluation corpora rather than
chosen: at ten words, the count matches a manual reading of which pages had genuinely produced
nothing.

The count is reported in four places, so that whichever way the output is being consumed the loss
is visible: as a note on the result, in the queue's status column, in the front matter when it is
enabled, and in the headless JSON report. Where recognition was off and the loss is more than a
rounding error, the note names recognition as the remedy.

Measured against a 5,168-page regulation library: **6.3%** of pages produced nothing without
recognition, falling to **0.1%** with it.

Requirement F1.3 · eight tests

### 4.6 Analysing a document before converting it

Which settings suit a document depends on what is inside it, and a user cannot always tell by
looking — a scanned appendix inside a typeset standard is invisible until the output is missing
it. On a five-thousand-page library the cost of choosing wrongly is an hour of conversion and a
result quietly incomplete.

**Analyse** examines a sample of each queued document and reports what it found and what follows
from it. It recommends; it never applies. In the interface, **Apply recommendation** sets the
controls and starts nothing, so the user sees what changed before committing. Headlessly, the
command line is obeyed as written unless `--auto-settings` is passed.

**What it looks at.** Nothing new is computed. Text coverage per page, ruled tables offered and
accepted, raster figures, vector diagram candidates and numbered section lines are all already
produced by the conversion pipeline; analysis reads them from a sample instead of discarding
them. One thing is additional: a few pages are recognised and compared with the text already in
the document, which is the only way to detect a text layer that exists but does not say what the
page says.

**What it concludes.** Each decision is taken from the signal that bears on it rather than from
the document's overall classification. That separation was forced by measurement: comparing a
sampled classification against a full pass, agreement did not improve with sample size at all,
because a classification is a hard partition of continuous signals and a document sitting at 4.9%
against a 5% threshold changes label on nothing. Judged on the *settings* the sample leads to, the
measurement behaves as expected. The label is shown to the user; the settings are what was tuned.

| Signal | Conclusion |
|---|---|
| Most pages have no text layer | A scan. Without recognition it converts to almost nothing |
| Some pages have little or no text layer | Recognition advised — the silent-loss case |
| Recognised text disagrees with the text layer | An old recognition layer. Force mode is likely to be more faithful |
| Ruled regions offered as tables, few accepted | The rules are drawn but the text layer does not place words in them; recognition recovers them from the page image |
| Vector diagrams present | Export them: their content is lines, not text |
| Sections numbered | Heading inference will give the output real structure |
| Nothing numbered | Heading inference would do nothing, and is said so |

**Sample size.** Sixty pages, spread evenly and offset from the front, because front matter is
unrepresentative. Sixty was the smallest sample reproducing every decision a full pass makes
across fourteen documents and 7,300 pages of the evaluation corpora; forty got four decisions
wrong. Accuracy is not monotonic above sixty, because what remains is single near-threshold
decisions flipping on which pages the sample lands on rather than a sample too small to see the
document.

**Cost.** Sampling is 2 to 6 seconds and nearly flat in document length. The recognition check
adds most of the remainder, bringing a whole analysis to between 6 and 37 seconds; it is skipped
where there is no text layer to check, and `--no-text-layer-check` turns it off.

**Over a batch.** One conversion runs under one set of settings, so each option is enabled if any
document wants it — except Force mode, which requires a majority, since forcing recognition over a
batch because one member has a poor text layer would multiply every other member's conversion
time for no gain.

Requirements F7.1 to F7.5 · fifteen tests

### 4.7 Operation without the interface

The software is a desktop program, which ruled out the use it is otherwise suited to: a load step
in a document pipeline, converting a library overnight. A command line mirroring the interface's
options now drives the same engine.

```
MarkItDownGUI.exe --convert <input> --output <folder> [options] [--report <file.json>]
MarkItDownGUI.exe --analyse <input> [--report <file.json>]
```

The compliance argument is that this adds an entry point and not a capability: the same converter
allow-list, the same egress guard, the same logging policy, the same engine. Nothing here converts
a document the interface could not, or writes anywhere the interface would not.

On the distinction from logging: the command prints filenames and progress to the console, as the
interface shows them on screen. Constraint A3 governs what is written to a *log file*, and is
unchanged. A caller redirecting console output to a file is making that choice for themselves, as
they would with any command-line program.

The JSON report records the settings used, each file's outcome with a typed failure reason, the
pages that produced no text, and — where `--auto-settings` was used — the advice that chose the
settings, so a run is explainable after the fact. Exit status distinguishes complete success,
partial failure, a usage error, and nothing to convert.

`--resume` skips files whose output is already present, so a batch stopped at file 150 of 200 is
continued rather than repeated.

Requirements F8.1 to F8.3 · eleven tests, plus verification of both entry points on the installed
artefact by `--self-check`

### 4.8 Long runs

A conversion of a large library takes hours, and the user is not sitting at the machine for them.
While a conversion or an analysis runs, the software asks Windows not to let the machine sleep on
its idle timer, and releases the request when the work ends. The request is per-thread, needs no
elevation and affects nothing outside this process, so it carries no implication for A4.

It holds off the idle timeout only. It does not stop a user closing the lid, an administrator
policy suspending the machine, or a forced shutdown, so the guide still tells the user the machine
must stay awake. It removes the commonest cause of an interrupted overnight conversion rather than
guaranteeing none can occur.

---

## 5. Architecture

Three layers with a one-way dependency: GUI → Engine → Libraries. The engine has no knowledge of
the GUI and is testable headlessly. This separation places the behaviour relevant to A1, A2 and A3
in one layer, which can be audited independently of the interface.

```
markitdown_gui/
├── cli.py                      # Headless entry point: --convert and --analyse
├── engine/                     # No GUI imports. Headless-testable.
│   ├── egress_guard.py         # A1 — process-wide network block
│   ├── registry.py             # A1 — builds the pruned converter set
│   ├── converter.py            # Orchestration; convert_file(path) -> ConversionResult
│   ├── advisor.py              # Examines a document and recommends settings
│   ├── coverage.py             # Per-page text-layer coverage analysis
│   ├── pagetext.py             # Page text with its ruled tables preserved
│   ├── headings.py             # Heading inference from section numbering
│   ├── assembly.py             # Splitting and merging for upload limits
│   ├── images.py               # Image export; the only module that writes image data
│   ├── estimate.py             # Folder scan and duration estimation
│   ├── calibration.py          # Corrects estimates to this machine's measured speed
│   ├── completeness.py         # Counts pages that produced no content
│   ├── wakefulness.py          # Holds off the idle timer during a long run
│   ├── ocr/
│   │   ├── engine.py           # RapidOCR wrapper, local model paths
│   │   ├── raster.py           # pypdfium2 page rendering
│   │   ├── tables.py           # Table-structure recognition
│   │   └── merge.py            # OCR and MarkItDown merge logic
│   ├── tempspace.py            # A2 — per-run temp dir, guaranteed teardown
│   ├── safelog.py              # A3 — redacting logger
│   └── errors.py               # Typed, user-presentable failures
├── gui/
│   ├── app.py                  # Main window; assembles the panels below
│   ├── models.py               # Queue items and the conversion event types
│   ├── queue_panel.py          # Input file list
│   ├── preview_panel.py        # Markdown preview
│   ├── controls.py             # Output folder and conversion options
│   ├── advice_panel.py         # Shows what analysis found; Apply and Dismiss
│   ├── progress.py             # Progress bars and status line
│   ├── worker.py               # Conversion and analysis worker threads
│   ├── state.py                # Interface lock state machine
│   └── settings.py             # Persisted preferences (no file history)
├── resources/
│   ├── models/                 # Pre-bundled OCR models (A1)
│   └── licences/               # Third-party licence texts
├── tests/
└── packaging/
    ├── markitdown_gui.spec     # PyInstaller
    ├── rthook_block_converters.py  # A1 — stubs for excluded converter modules
    ├── launcher.py             # Frozen entry point and --self-check
    └── installer.iss           # Inno Setup
```

Code conventions — typing, return contracts, error handling, docstrings and comment style — are
documented in `CONTRIBUTING.md` and enforced by the tooling described in §7.3. Measured conformance
is recorded in `docs/CODE_QUALITY_BASELINE.md`.

---

## 6. Third-party components and licensing

### 6.1 Summary position

Every component is under a permissive licence (MIT, BSD, Apache-2.0, PSF or equivalent). There is
no strong copyleft obligation on the distributed application. Two components warrant explicit
explanation and are addressed in §6.4.

Obligations discharged: retention of copyright and licence notices for all bundled components.
They are collected into `resources/licences/` and installed with the application, in the
`_internal\licences` folder of its installation directory, indexed by `THIRD-PARTY-NOTICES.md`.
The notices list exactly what ships: the runtime packages in the lockfile, and PyInstaller, whose
bootloader is compiled into the executable (requirement L1.1).

**Correction, 3 November 2026.** This section said the notices were also shown in an
**About → Licences** dialog in the application. There is no such dialog and there never was;
shipping the texts with the application is what discharges the obligation. Separately, every
release up to 0.4.1 listed the build and test tools as bundled components, because the notices
were collected from everything installed in the build environment: 0.4.1 named 100 components
where 57 ship. Fixed in 0.4.2.

### 6.2 Primary components

| Component | Version | Licence | Role |
|---|---|---|---|
| MarkItDown | pinned at build | MIT © Microsoft Corporation | Core conversion library |
| RapidOCR | pinned at build | Apache-2.0 | OCR engine |
| PP-OCR models (detection, recognition, classification) | pinned | Apache-2.0 | OCR model weights, pre-bundled |
| Table-structure model | pinned | Apache-2.0 | Image table to Markdown table |
| Python | 3.12.x | PSF License | Runtime, redistributed |
| Tcl/Tk (via Tkinter) | bundled with Python | BSD-style (Tcl/Tk licence) | GUI toolkit |

### 6.3 Dependency inventory

Expected licences below. All are verified at build time by SBOM generation (§7.3); the generated
CycloneDX SBOM, not this table, is the authoritative record supplied to compliance.

| Package | Expected licence | Purpose |
|---|---|---|
| beautifulsoup4 | MIT | HTML parsing |
| markdownify | MIT | HTML to Markdown |
| charset-normalizer | MIT | Encoding detection |
| defusedxml | PSF-2.0 | Hardened XML parsing (§8) |
| magika | Apache-2.0 | File-type detection |
| pdfminer.six | MIT | PDF text extraction |
| pdfplumber | MIT | PDF text, layout and regions |
| mammoth | BSD-2-Clause | DOCX conversion |
| lxml | BSD-3-Clause | XML/HTML processing |
| python-pptx | MIT | PPTX parsing |
| pandas | BSD-3-Clause | Spreadsheet tabulation |
| openpyxl | MIT | XLSX reading |
| xlrd | BSD-3-Clause | Legacy XLS reading |
| olefile | BSD-2-Clause | Outlook `.msg` parsing |
| pypdfium2 | Apache-2.0 / BSD-3-Clause | PDF page rasterisation |
| PDFium (bundled in above) | BSD-3-Clause | Rendering engine |
| onnxruntime | MIT | ML inference (Magika and OCR) |
| opencv-python | Apache-2.0 | Image pre-processing |
| Pillow | MIT-CMU (HPND) | Image handling |
| numpy | BSD-3-Clause | Numerics |
| shapely | BSD-3-Clause | OCR geometry |
| pyclipper | MIT (Clipper: Boost Software License) | OCR polygon clipping |
| PyYAML | MIT | OCR configuration |
| omegaconf | BSD-3-Clause | OCR configuration |
| tqdm | MPL-2.0 / MIT dual | Progress (library-internal) |
| colorlog, six | MIT | Utility |
| requests | Apache-2.0 | Present as a transitive dependency; neutralised, see §9.1.4 |

### 6.4 Items warranting explanation

**PyInstaller — GPL-2.0 with the bootloader exception.** PyInstaller is a build tool and is not
redistributed as part of the product. The only PyInstaller-authored code inside the executable is
the bootloader, which carries an explicit exception permitting distribution of applications under
any licence, including proprietary and closed-source. No copyleft obligation attaches to the
application code.

**tqdm — dual MPL-2.0 / MIT.** MPL-2.0 is file-level weak copyleft: obligations attach only to
modified MPL files. tqdm is redistributed unmodified, so the sole obligation is notice retention,
which is satisfied. It may alternatively be taken under MIT.

Inno Setup, used to build the installer, is under a modified-BSD licence and is likewise a build
tool rather than a redistributed component.

### 6.5 Licences explicitly avoided

PyMuPDF (`fitz`) is prohibited in this project. It is the most common PDF-rasterisation library and
is licensed AGPL-3.0, which imposes source-disclosure obligations incompatible with distributing an
internal corporate application. `pypdfium2` (Apache-2.0 / BSD-3-Clause) is used instead.

Surya OCR (GPL-3.0, with a separate commercial licence) was evaluated and rejected on licensing
grounds despite strong technical performance.

The full inventory, with the resolved licence of every shipped component, is in
`compliance/LICENCE_INVENTORY.md` and `compliance/SBOM-cyclonedx.json`.

---

## 7. Packaging, installation and build

### 7.1 Packaging

PyInstaller, one-folder mode. One-folder is chosen over one-file because one-file mode unpacks the
entire application into `%TEMP%` on every launch, which is slow, leaves transient files on disk,
and is a known trigger for application-control and endpoint-detection heuristics. The user still
receives a single installer executable.

UPX compression is disabled, as compressed executable sections are a common source of antivirus
false positives.

### 7.2 Installer

Inno Setup 6, configured for per-user installation:

| Property | Value |
|---|---|
| Privileges | `PrivilegesRequired=lowest` — no administrator rights |
| Install location | `%LOCALAPPDATA%\Programs\MarkItDownGUI\` |
| Registry | Uninstall entry under `HKCU` only |
| Shortcuts | User's own Start Menu; optional desktop shortcut |
| System changes | None. No service, driver, scheduled task, shell extension, file association or `PATH` modification |
| Uninstall | Removes the application directory and `HKCU` entry; offers removal of `%APPDATA%\MarkItDownGUI\` |
| Size | ~450–750 MB installed |

File associations and shell integration are omitted to keep the system footprint, and therefore the
review surface, minimal.

### 7.3 Build process

**Before the build.** A clean Python 3.12 virtual environment in `%USERPROFILE%\.markitdown-gui\venv`,
with the runtime dependencies installed from the lockfile (`build/requirements.lock`) and the build
and test tooling from `build/requirements-dev.txt`, both pinning every version exactly, and the
recognition models fetched. The commands are in the README. These are one-time setup, not part of
the build command.

Build output goes to `%USERPROFILE%\.markitdown-gui\build`. It is outside `AppData` because a build
run from inside a packaged Windows application has its `AppData` writes silently redirected into
that application's private storage, which is what happened to the builds from 0.3.0 to 0.4.1.

**Correction, 3 November 2026.** This section described the lockfile as hash-pinned. It never has
been: it pins all 57 runtime packages to exact versions but carries no hashes, so pip does not
verify the downloaded files against known digests. The description is now accurate. Adding hashes
would strengthen the supply-chain guarantee and remains open. The development requirements were
also incomplete, omitting ruff, mypy and PyInstaller, so an environment built from them could not
pass the gates; they are now complete and pinned.

**The build command.** `python tools/build_release.py` runs the following in order. A failure at
any step stops the build, so no artefact can be produced from a tree that does not satisfy them.

1. Bundled model hashes verified against the pinned manifest (§9.1.4).
2. **Quality gates:** `ruff check`, `ruff format --check`, `mypy --strict`. Configuration is in
   `pyproject.toml`; conventions are in `CONTRIBUTING.md`.
3. **Test suite**, including the A1, A2 and A3 compliance tests.
4. **Traceability check**, which fails if any requirement in `tools/requirements_registry.py` cites
   a test that no longer exists, or if `docs/TRACEABILITY.md` is out of date.
5. Licence texts collected into `resources/licences/`.
6. PyInstaller build with the explicit exclusion list (§9.1.2).
7. **Frozen self-check**, run against the built artefact, verifying the controls in §9 on the
   product rather than on the source tree.
8. Inno Setup packaging.
9. SHA-256 of the installer recorded, together with a build report.

**What runs where.** Every step runs inside the build's own Python process except three, which
are separate programs because there is no in-process alternative: ruff, a compiled binary with no
Python interface; Inno Setup's compiler, a native Windows program with no Python interface; and
the frozen self-check, whose purpose is to execute the built artefact. Those three are started
only through `tools/external_programs.py`, which names each by an absolute path and passes no
command through a shell. It is the single declared exception to the project-wide lint rule
banning process launches, and it is not shipped.

**The SBOM.** `compliance/SBOM-cyclonedx.json` is a committed artefact describing the lockfile. The
build command does not regenerate it, so it must be regenerated when the lockfile changes.

**Correction, 30 September 2026.** This section previously listed creating the virtual
environment, installing from the lockfile and generating the SBOM as steps of the build command.
The command has never done any of the three: the first two are the manual setup above, and the
SBOM is maintained separately. The list now describes what the command actually runs.

Build instructions are documented sufficiently for an independent party to reproduce the artefact.

---

## 8. Security considerations

All input is treated as potentially hostile, because a user may convert a document received from
outside the organisation.

| Threat | Mitigation | Verified by |
|---|---|---|
| XML external entity (XXE) attacks | `defusedxml` used for XML parsing; external entity resolution disabled | Dependency configuration |
| Zip bombs and nested archives | Extraction depth, member count and total-size caps enforced | `test_stress.py::test_nested_archives_are_handled`, `::test_highly_compressible_archive_does_not_exhaust_memory` |
| Path traversal via archive member names | Member paths sanitised; extraction confined to the per-run temporary directory | `test_stress.py::test_archive_with_traversal_member_name` |
| Path traversal via image part names when exporting | Output filenames are generated, never derived from document content; the sidecar folder name is sanitised | `test_image_export.py::test_malicious_image_name_cannot_escape`, `::test_docx_with_traversal_image_part_stays_contained` |
| Malformed documents triggering parser faults | Parsing exceptions caught per file; the batch continues | `test_stress.py::test_malformed_files_fail_safely`, `::test_one_bad_file_does_not_stop_a_batch` |
| A file whose extension does not match its content | Content-based type detection; failure is typed, not a crash | `test_stress.py::test_extension_mismatch_does_not_crash` |
| Resource exhaustion on very large files | Page and memory ceilings, with user warning and clean cancellation | `test_stress.py::test_large_pdf_converts_completely` |
| Macro or active content in Office files | Never executed. Office files are read as ZIP and XML data; no Office automation, no COM, no macro interpreter is involved | Architecture; no such dependency is present |

**Attack surface.** The application listens on no port, opens no socket, exposes no IPC endpoint,
starts no other program, and has no update mechanism. Its only inputs are files the user
explicitly selects.

It starts no other program because a launched program would sit outside every control in §9, with
its own network access, logging and write locations. The one launch the product used to make,
opening the output folder in File Explorer, was replaced in 0.4.1 by a button that copies the
folder's path for the user to paste. A lint rule banning the process-launching APIs is a build
gate (§7.3).

A dependency is held to the same standard. MarkItDown's image and audio converters are written to
pipe a document's bytes into ExifTool, found through the `EXIFTOOL_PATH` environment variable.
That discovery sits in a code path this application does not call, so nothing is launched, but
that is by construction rather than by intent, and an upstream change could alter it silently. A
compliance test therefore plants an ExifTool, runs every conversion path, analysis and the
headless entry point, and fails if anything reaches it; a companion test proves the detector
catches MarkItDown's ExifTool route when it is driven directly. Requirement A1.5.

---

## 9. Operating constraints and how they are satisfied

Each constraint below states the mechanism that satisfies it and the tests that verify it. The
complete requirement-by-requirement matrix, generated from the test suite, is in
`docs/TRACEABILITY.md`; it is regenerated at build time and the build fails if any cited test no
longer exists.

### 9.1 A1 — Fully local operation

The application performs no network communication. It does not upload files, call any cloud API,
check for updates, send telemetry, or download models or resources at runtime. All processing
occurs on the user's machine using components bundled in the installation package.

Four independent controls enforce this. Each is individually sufficient to prevent a given class of
network activity; together, no single failure or oversight results in network access.

#### 9.1.1 Control 1 — Converter registry pruning

MarkItDown normally auto-registers all 20 of its converters, including the six network-capable ones
listed in §2.3. The engine does not call the default registration path. `engine/registry.py`
constructs a `MarkItDown` instance with `enable_builtins=False` and explicitly registers only the
approved offline converters, by name, from a hard-coded allow-list.

Even if a network-capable converter's code were present, it could not be selected to handle a file.

A test asserts that the registered set equals the allow-list exactly, and a further test fails if
the upstream library gains a converter that has not been assessed — so a dependency update cannot
silently widen the set.

Requirement A1.1 · `test_compliance_a1_network.py::test_registry_contains_only_offline_converters`,
`::test_excluded_converter_is_not_registered`,
`::test_upstream_has_not_added_an_unreviewed_converter`

#### 9.1.2 Control 2 — Code excluded from the package

The PyInstaller specification lists the modules backing the excluded converters — the YouTube,
Wikipedia, Bing and both Azure converters — plus the `azure-*` and `youtube-transcript-api`
distributions, as explicit build exclusions. They are not installed into the build environment and
are not present in the shipped package.

Excluding those modules outright would break the library's own package import, so a PyInstaller
runtime hook installs a stub in place of each. Constructing a stub raises.

The capability therefore does not exist on disk. Because this concerns the built product rather
than the source tree, it is verified against the installed application by
`MarkItDownGUI.exe --self-check`, which asserts that each excluded module is a stub, that
constructing it is refused, and that each cloud client library cannot be imported.

An earlier revision of the exclusion list named a module that does not exist
(`_content_understanding_converter` rather than `_cu_converter`), and the verification of the day
searched for a filename and so reported a pass. The self-check was changed to assert positively
that each module *is* a stub, which is a claim that cannot pass vacuously. The finding and its
correction are recorded in `compliance/COMPLIANCE_PACK.md`.

Requirement A1.2 · frozen self-check; directory listing of the installed application

#### 9.1.3 Control 3 — Runtime egress block

At process start, before any converter is constructed, `engine/egress_guard.py` installs a
process-wide guard at the Python socket layer. It replaces `socket.socket.connect`, `connect_ex`
and `sendto`, and `socket.create_connection`, `getaddrinfo` and `gethostbyname`. Any attempt to
open an outbound connection, or to resolve a name, raises. The guard is installed unconditionally
and there is no user-accessible setting to disable it.

Loopback is permitted. A loopback connection cannot carry data off the device, so the guarantee is
unaffected; the permission exists because the standard library implements `socketpair` over
loopback on Windows and may reach for it without the application asking. Measurement found no
component of this software opening a loopback connection, so the permission is a precaution rather
than a requirement. It previously cited a process pool, which does not exist; see §3.3.

A network call from any component, including one introduced by a future dependency update, fails
immediately rather than silently succeeding.

Requirement A1.3 · nine tests in `test_compliance_a1_network.py`, covering raw sockets, DNS
resolution, `create_connection`, UDP, and the `requests` and `urllib` libraries, and asserting that
loopback remains available

#### 9.1.4 Control 4 — All models pre-bundled at build time

RapidOCR and RapidTable download their model files from the internet on first use. This is
incompatible with A1.

The models are downloaded once, at build time, on the build machine, verified against pinned
SHA-256 hashes, embedded in `resources/models/`, and the recognition engines are configured with
absolute local paths to them. A missing model raises rather than falling back to a download. The
download code path is not reachable at runtime, and Control 3 blocks it if it were.

`tools/fetch_models.py` is the only part of the project permitted to use the network, and it runs
only on the build machine.

The same principle applies to Magika, whose model ships inside its own package.

During development, the table recogniser attempted to fetch its model from `modelscope.cn` on first
construction. The egress guard blocked the attempt and the failure was visible immediately; the
model was added to the build-time bundle. This is recorded in `compliance/COMPLIANCE_PACK.md` as
evidence that the control functions against a real, unanticipated attempt.

Requirement A1.4 · `test_compliance_a1_network.py::test_all_ocr_models_are_present_locally`,
`::test_table_model_is_present_locally`, `::test_ocr_engine_constructs_without_network`,
`::test_table_recogniser_constructs_without_network`

#### 9.1.5 Verification evidence

- **Static.** Directory listing of the installed application showing the absence of excluded
  modules.
- **Dynamic.** A full conversion run over the complete test corpus, with OCR enabled, captured
  under Wireshark and Sysinternals TCPView, evidencing zero outbound connections.
- **Automated.** 21 test cases in `tests/test_compliance_a1_network.py`, run as a build gate.

All three are included in `compliance/COMPLIANCE_PACK.md`.

### 9.2 A2 — No transfer, duplication or retention of content

User documents are read once, processed in memory, and written only to the output folder the user
selects. The application does not copy source files, cache content, or maintain a recent-files
list, and leaves its own installation directory unchanged by use.

#### 9.2.1 Data flow

```
User file (read-only)  →  memory  →  Markdown  →  user-selected output folder
```

There is no other destination. The application never writes into its own installation directory,
never writes to a shared or network location, and never transmits data.

#### 9.2.2 Specific guarantees

| Guarantee | Implementation |
|---|---|
| Source files are never modified | Opened read-only. No write handle is obtained on an input file. |
| Source files are never copied | Content is streamed into memory. No copy is made to any staging area. |
| No content cache | Converted Markdown exists in memory and in the output file only. Nothing is written to `%APPDATA%`, `%TEMP%` or the install directory for caching. |
| No recent-files list | Not implemented. The settings file stores window geometry, OCR mode and the last output folder only (§9.2.4). |
| No thumbnails or previews on disk | The preview pane renders from memory. |
| Install directory unchanged by use | Nothing in the application writes to its own directory. Verified by SHA-256 manifest comparison before and after heavy use. |
| No crash dumps containing document data | Faulthandler and crash-dump generation disabled in the packaged build. |

Requirement A2.1, A2.2 · `test_compliance_a2_retention.py::test_conversion_does_not_modify_source_files`,
`::test_conversion_creates_no_files_outside_the_output_folder`,
`::test_output_written_only_to_chosen_folder`,
`::test_collision_rename_does_not_destroy_existing_output`,
`::test_collision_skip_leaves_original_untouched`,
`test_image_export.py::test_no_image_is_written_outside_the_output_folder`

#### 9.2.3 Temporary file handling

Three operations cannot be performed purely in memory: ZIP recursion, some `.msg` extraction paths,
and OCR page rasterisation for very large PDFs where holding all page images in memory is
impractical.

For these:

- A single temporary directory is created per conversion run beneath the user's own `%TEMP%`, with
  a randomised name and default per-user ACLs.
- It is removed in a `finally` block, so teardown occurs on success, on handled error and on
  unhandled exception alike.
- A process-exit handler and a startup sweep remove any directory orphaned by a hard kill, such as
  task-manager termination or power loss. The sweep matches only directories carrying the
  application's own prefix.
- No temporary file is created outside this directory, and none is created in the installation
  directory or the output directory.

Requirement A2.3 · five tests in `test_compliance_a2_retention.py`, covering the success path, the
exception path, nested content, isolation between concurrent runs, and the orphan sweep

#### 9.2.4 The settings file

`%APPDATA%\MarkItDownGUI\settings.json` persists exactly: window size and position, OCR
enabled/mode/marking flags, image mode and its sub-options, collision policy, and the output folder
path. It contains no input file names, no input paths and no document content. The output folder
path is a directory the user chose; it is stored so they need not re-select it each session, and it
can be cleared from the interface.

The test asserts this structurally, against the fields of the settings object, so a field capable
of holding input identity cannot be added without the test failing.

Requirement A2.4 · `test_compliance_a2_retention.py::test_settings_contain_no_input_file_identity`

#### 9.2.5 Content in the output folder

Two features write document content into the folder the user selected, by their instruction. Both
are recorded here so the data-handling picture is complete.

**Exported image files.** When image export is enabled (§2.5), image files are written into a
sidecar folder inside the output folder and nowhere else. The feature is off by default. Image
filenames and paths are never logged, as with every other file identity (§9.3).

**Embedded images retained inline.** Where the inline image mode is selected, base64-encoded image
data from the source document remains in the output `.md` file. This is the selected behaviour; the
default mode replaces such payloads with a placeholder.

### 9.3 A3 — No logging of file names, paths or content

No file name, file path or document content is written to any log, regardless of log level and
regardless of whether logging is enabled.

#### 9.3.1 Implementation

- Logging is off by default. The application produces no log file unless a user explicitly enables
  diagnostics in settings; until then, records are routed to a null handler.
- Redaction operates in two layers. A filter rewrites the message and its arguments before any
  handler formats them. A formatter then redacts the fully formatted record, which is the only
  layer able to reach an exception traceback.
- Redaction combines pattern matching against path-shaped text with an explicitly registered set of
  the values in play, so a value that is not path-shaped — a bare filename stem, for instance — is
  also removed.
- Handlers are attached to the root logger, so a third-party library's logging is subject to the
  same policy and cannot bypass it.
- Errors are reported to the user in the interface, where naming the failing file is necessary.
  Error objects carry a generic message for logging and a specific one for display (§3.5); the
  specific form is never written to a log.
- Log files, when enabled, are size-capped, rotated, and written only beneath `%APPDATA%`.

#### 9.3.2 Enforcement

An automated test converts the full test corpus — using files with deliberately distinctive names
and content — with diagnostics forced on at maximum verbosity, then asserts that no log record
contains any of those names, paths or content strings.

A test that asserts an absence can pass because the thing it checks never ran. This suite therefore
also emits a canary value through the same pipeline and asserts it arrives, proving the log
pipeline is live at the moment the absence is asserted.

Requirement A3.1, A3.2 · eight tests in `test_compliance_a3_logging.py`, plus
`test_image_export.py::test_exported_image_paths_are_never_logged` and
`test_conversion.py::test_errors_do_not_leak_paths_in_str`

### 9.4 A4 — Standalone, non-administrator installation

The product is delivered as one `.exe` installer containing every component required to run,
including the Python runtime, all libraries and all OCR models. It installs to the user's own
profile (`%LOCALAPPDATA%`), requires no administrator rights, installs no service, driver or system
component, and writes no registry keys outside `HKEY_CURRENT_USER`. Configuration is in §7.2.

Because this concerns the installer rather than the source tree, it is verified by installing,
inspecting, uninstalling and reinstalling on a target machine: no elevation prompt appears, and the
registry footprint is a single uninstall entry under the current user. Results are recorded in
`compliance/COMPLIANCE_PACK.md`.

Requirement A4.1 · clean-machine install report

### 9.5 Outstanding item — code signing

The release artefacts are unsigned. Code signing or application allow-listing is under discussion
with the security team and will be incorporated when a certificate or allow-listing route is
confirmed. This is the primary deployment risk; see §10.1.

---

## 10. Risks and limitations

### 10.1 Deployment risks

| Risk | Status |
|---|---|
| An unsigned executable may be blocked by AppLocker, WDAC or SmartScreen, or flagged by EDR. PyInstaller output is a known source of antivirus false positives. | Open. Code signing or allow-listing under discussion with security. Primary deployment risk. |
| Hash-based allow-listing would require re-approval on every rebuild | Mitigated by planning few, well-tested releases |
| Install size (~450–750 MB) may strain the deployment channel | Reducible by approximately 200 MB by substituting extension-based type detection for Magika, if required |

### 10.2 Functional limitations

- Diagram structure is not recovered (§4.3). Labels are extracted; relationships are not.
- SmartArt in PowerPoint is not extracted by the upstream library.
- Visio (`.vsdx`) is not supported in any form.
- Complex PDF layouts — multi-column text, nested tables — convert imperfectly. This is inherent to
  text-layer extraction.
- Tables that are not ruled are not recovered from the text layer, because detecting them by column
  alignment shreds prose into columns (§4.1.1). They are recovered by recognition instead, where
  the result is marked as recognised.
- PDFs carry no heading information. Heading structure can be inferred from section numbering
  (§4.4) where a document numbers its sections, but a document that does not will convert flat.
- OCR accuracy varies with scan quality. Poor scans produce errors; marking (§4.2) exists so these
  are identifiable.
- OCR is slow, at roughly 0.5 to 2 seconds per page per core. A 500-page scanned PDF takes several
  minutes. This is inherent to CPU-based OCR.
- Audio files are not supported (§2.4).
- Images yield OCR text and tables, not EXIF metadata (§2.4) and not descriptions of their visual
  content.
- Password-protected files cannot be converted; this is detected and reported as such rather than
  as a damaged file.
- Markdown is a lossy target. Precise formatting, embedded objects and layout are not preserved.
- Vector diagram detection (§2.5.2) is experimental and produces false positives on some page
  furniture. It is off by default.

---

## 11. Support and maintenance

- **Vulnerability response.** The pinned dependency set is periodically checked against advisory
  databases. A vulnerability in a bundled component is assessed for reachability in this
  application, and where warranted a patched release is built, tested and reissued through the same
  approval route.
- **Versioning.** Semantic versioning. Each release carries its SBOM and installer SHA-256.
- **No auto-update.** Updates are manual and deployed through the approved channel; the application
  never contacts an update server (A1).

---

## 12. Companion documents

| Document | Contents |
|---|---|
| `docs/TRACEABILITY.md` | Every requirement, its mechanism, its implementing modules and the tests that verify it. Generated from the test suite. |
| `compliance/COMPLIANCE_PACK.md` | The review pack for security and compliance assessment. |
| `compliance/LICENCE_INVENTORY.md` | Resolved licence of every shipped component. |
| `compliance/SBOM-cyclonedx.json` | CycloneDX software bill of materials. |
| `compliance/TEST_REPORT.md` | Test suite composition and results. |
| `compliance/PERFORMANCE_REPORT.md` | Measured throughput and memory behaviour. |
| `docs/CODE_QUALITY_BASELINE.md` | Code quality tooling, baseline and measured outcome. |
| `CONTRIBUTING.md` | Code conventions, enforced by the tooling in §7.3. |
| `USER_GUIDE.md` | End-user instructions. |
| `README.md` | Developer overview and the reasoning behind the main design decisions. |
