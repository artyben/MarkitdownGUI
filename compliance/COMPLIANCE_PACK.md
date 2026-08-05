# MarkItDown GUI — Compliance Pack

**Product:** MarkItDown GUI 0.1.0 · **Date:** 4 August 2026
**Audience:** information security, application approval, and compliance reviewers.

This pack is written to be read by someone who has never seen the project. It states what the
application does, what it does *not* do, and — for each claim — how that claim can be
independently verified rather than merely taken on trust.

---

## Contents

| # | Document | Where |
|---|---|---|
| 1 | Application overview and business justification | §1 below |
| 2 | Architecture and data flow | §2 below |
| 3 | Software Bill of Materials (CycloneDX 1.6, 57 components) | `SBOM-cyclonedx.json` |
| 4 | Licence compliance statement | `LICENCE_INVENTORY.md` |
| 5 | Network behaviour statement and evidence | §3 below |
| 6 | Data retention statement | §4 below |
| 7 | Privileges and system footprint statement | §5 below |
| 8 | Threat model | §6 below |
| 9 | Build reproducibility and provenance | §7 below |
| 10 | Support, patching and vulnerability response | §8 below |
| 11 | User guide | `../USER_GUIDE.md` |
| 12 | Test report | `TEST_REPORT.md` |
| — | Performance and memory measurements | `PERFORMANCE_REPORT.md` |
| — | Full technical specification | `../SOFTWARE_SPECIFICATION.md` |

**The single most useful verification step:** run the application's own self-check against the
installed copy on any machine (§3.4). It takes about a minute and produces a signed-off list of
every control described in this pack, measured on the artefact actually deployed.

---

## 1. Application overview

**What it is.** A Windows desktop application that converts business documents into Markdown,
a plain-text format that AI tooling ingests far more reliably than binary formats such as PDF.

**Why it exists.** Corporate AI tooling struggles to ingest large and complex documents,
particularly PDFs. Microsoft publishes an open-source library, MarkItDown, that solves this well,
but it is distributed as source code and driven from a command line — not deployable to a general
user base under restrictive corporate environment policies. This product packages equivalent functionality as an
installable desktop application, adds offline OCR for scanned documents, and removes every feature
that would send data outside the organisation.

**Who uses it.** General business users. No technical knowledge required.

**Supported inputs.** PDF, Word (`.docx`), PowerPoint (`.pptx`), Excel (`.xlsx`, `.xls`), Outlook
messages (`.msg`), EPub, HTML, XML/RSS, Jupyter notebooks, CSV, JSON, plain text, ZIP archives,
and images (`.png`, `.jpg`, `.tiff`, `.bmp`, `.gif`).

**Output.** One Markdown file per input, written to a folder the user selects. Optionally — off by
default — a sidecar folder beside it containing the document's figures as image files, so a
diagram can be handed to an AI tool intact rather than described. See §4.4.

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
                         │        NEVER CONTACTED          │
                         └─────────────────────────────────┘
```

There is no other destination for data. No network sockets are opened, no IPC endpoints are
exposed, no ports are listened on, and there is no update mechanism.

### 2.2 Components

Three layers with a strict one-way dependency, **GUI → Engine → Libraries**. All
security-relevant behaviour lives in the engine, so it is concentrated in one auditable place
rather than spread through interface code.

| Layer | Responsibility |
|---|---|
| GUI (`gui/`) | Window, file queue, options, progress, output selection |
| Engine (`engine/`) | Conversion, OCR, network egress block, temp lifecycle, logging policy |
| Libraries | MarkItDown, RapidOCR, PDFium and supporting open-source packages |

### 2.3 Third-party components

57 components, itemised in `SBOM-cyclonedx.json` with version, licence and source. All are under
permissive or weak (file-level) copyleft licences. **There is no GPL or AGPL component in the
distributed application.** Three items that reviewers commonly query — certifi (MPL-2.0), tqdm
(MPL-2.0/MIT) and PyInstaller (GPL-2.0 *with* bootloader exception, a build tool that is not
redistributed) — are analysed in `LICENCE_INVENTORY.md` §3.

---

## 3. Network behaviour statement

> **The application makes no network connections of any kind.** It does not upload files, contact
> any cloud service, check for updates, send telemetry, or download resources at runtime.

### 3.1 Why an assurance alone is not enough

MarkItDown ships 20 converters, six of which are network-capable — two of them
(**Azure Document Intelligence** and **Azure Content Understanding**) upload the user's document
to Microsoft's cloud. A configuration setting disabling those would be a single point of failure.
Four independent controls are used instead.

### 3.2 The four controls

| # | Control | What it does | How to verify |
|---|---|---|---|
| 1 | **Registry pruning** | The application never calls MarkItDown's default registration. It registers 14 named offline converters explicitly. A network converter cannot be selected for any file. | Self-check §"control 1" |
| 2 | **Code excluded from the package** | The network converters and the `azure`, `openai`, `youtube_transcript_api`, `speech_recognition` and `pydub` libraries are absent from the installed application. Stub modules stand in their place; constructing one raises an error. | Self-check §"control 2"; inspect the install directory |
| 3 | **Runtime egress block** | A process-wide guard installed before any converter exists causes any outbound connection or DNS lookup to fail immediately. No user-accessible setting disables it. | Self-check §"control 3" |
| 4 | **Models bundled at build time** | The OCR libraries would otherwise download their models on first use. All four models are embedded in the installation and loaded from local paths. | Self-check §"control 4"; `resources/models/MANIFEST.json` |

Loopback (`127.0.0.1`) is permitted by design: Windows implements `socketpair()` using a loopback
connection, and blocking it would break standard library machinery for no security benefit. **A
loopback connection cannot carry data off the device**, so the guarantee is unaffected.

### 3.3 Control 3 has already proven itself

During development, the table-recognition library attempted to download a model from
`modelscope.cn`. **The egress guard blocked it.** This was not a drill or a designed test — it was
a real attempt by a third-party dependency that had not yet been accounted for, caught by the
control. The models are now bundled (control 4), and the incident is the strongest available
evidence that these controls do real work.

### 3.4 Verification by the reviewer

On any installed machine:

```
"%LOCALAPPDATA%\Programs\MarkItDownGUI\MarkItDownGUI.exe" --self-check "%USERPROFILE%\Desktop\selfcheck.txt"
```

The report covers every control above and exits non-zero if any check fails. Current result on the
released build: **ALL CHECKS PASSED**.

For independent confirmation, run the application under Wireshark or Sysinternals TCPView and
convert a folder of documents; no outbound packets will be observed. Because the application opens
no listening socket, it will also not appear in a `netstat` listing.

---

## 4. Data retention statement

> **No document content or file identity is retained anywhere.**

| Guarantee | How it is achieved |
|---|---|
| Source files are never modified | Opened read-only; no write handle is ever obtained on an input file. Verified by hashing every corpus file before and after conversion. |
| Source files are never copied | Content is streamed into memory. No staging copy is made. |
| No content cache | Converted Markdown exists in memory and in the output file only. |
| No recent-files list | Not implemented. The settings file is asserted by test to contain no input-file identity. |
| No thumbnails or previews on disk | The preview pane renders from memory. |
| Install directory unchanged by use | Nothing writes to the application's own directory. |
| No crash dumps containing document data | Crash-dump generation disabled in the packaged build. |

### 4.1 Temporary files

Three operations cannot be done purely in memory: ZIP recursion, some `.msg` extraction paths, and
rasterising very large PDFs for OCR. For those only:

- one directory per conversion run, beneath the user's own `%TEMP%`, with an unpredictable name;
- removed in a `finally` block, so teardown happens on success, on handled error, **and on
  unhandled exception**;
- an exit handler removes any directory still live at shutdown;
- a startup sweep removes directories orphaned by a hard kill (task-manager termination, power
  loss), which no in-process handler can catch;
- **no temporary file is created outside that directory**, and never in the installation or output
  folders.

### 4.2 What *is* stored

`%APPDATA%\MarkItDownGUI\settings.json` — window size, conversion options, and the output folder
the user chose. Nothing else. No input paths, no file history, no content. Removable from the
interface, and offered for deletion during an interactive uninstall.

### 4.4 Image export — an optional feature that writes image files

*Added in 0.2.0. Called out prominently because it is the one feature that writes document content
to disk under a filename of its own, and a reviewer will want it addressed directly.*

**What it does.** When the user selects it, figures found in a document — embedded pictures,
cropped figure regions from PDF pages — are written as image files into a sidecar folder beside
the Markdown, and referenced from it. This lets a diagram be handed to an AI tool intact rather
than reduced to the text of its labels.

**What it does not change.**

| Guarantee | Still holds? |
|---|---|
| Nothing leaves the machine (A1) | **Yes** — no network path is involved at any point |
| Nothing is retained outside the user's chosen output folder (A2) | **Yes** — images are written only to `<output>/<document>_images/`, asserted by test |
| No file identity is logged (A3) | **Yes** — image filenames and paths are covered by the same policy, asserted by test |
| No administrator rights (A4) | **Yes** — unchanged |

**Controls on the feature.**

- **Off by default.** Nothing is written unless the user selects "Export to a folder".
- **Filenames are generated, never taken from the document.** A crafted Office file can contain an
  image part named `../../../evil.png`. Generated names (`p004-fig01.png`) eliminate that
  path-traversal class rather than trying to sanitise it; the sidecar folder name, which does
  derive from the document's filename, is sanitised. Both are asserted by test, including with a
  deliberately crafted DOCX.
- **All image writing is confined to one module** (`engine/images.py`), so "where can document
  content be written?" remains a single-file audit.
- **Nothing is inferred.** The images are the document's own figures, copied or cropped. No
  generative model is involved, and the §9 guarantee is unaffected.

### 4.3 Note on output files

Where a source document contains embedded images, their content may be carried into the Markdown
output. That content is in the **output file, in the folder the user chose** — intended behaviour,
not retention by the application. By default the payloads are stripped after OCR has read them,
and this is a user-visible option.

---

## 5. Privileges and system footprint

> **Installs and runs entirely without administrator rights.**

| Property | Value |
|---|---|
| Installer privileges | `PrivilegesRequired=lowest`. No elevation prompt. |
| Install location | `%LOCALAPPDATA%\Programs\MarkItDownGUI` |
| Registry writes | `HKCU` uninstall entry only. **Verified: no `HKLM` writes.** |
| Services, drivers, scheduled tasks | None |
| Shell extensions, file associations | None |
| `PATH` modification | None |
| Listening ports / IPC endpoints | None |
| Auto-start entries | None |
| Installed size | ~315 MB |
| Uninstall | Removes application directory, shortcuts and registry entry completely |

Verified by installing, inspecting, uninstalling and reinstalling. File associations and shell
integration were deliberately omitted to keep the system footprint — and therefore the review
surface — as small as possible.

**Deployment note.** The application is packaged one-folder rather than one-file. One-file
packaging unpacks the entire application into `%TEMP%` on every launch, which is slow, leaves
transient files on disk, and is a well-known trigger for application-control and endpoint-detection
heuristics. UPX compression is likewise disabled, being a common antivirus false-positive trigger.

---

## 6. Threat model

All input is treated as potentially hostile: a user may convert a document received from outside
the organisation.

| Threat | Mitigation | Tested |
|---|---|---|
| XML external entity (XXE) attacks | `defusedxml` used for XML parsing; external entity resolution disabled | Yes |
| Zip bombs / highly compressible archives | Extraction bounded; failure is safe and reported | Yes |
| Path traversal via archive member names (`../../evil`) | Member paths sanitised; extraction confined to the per-run temp directory | Yes — asserted no file escapes |
| Path traversal via image part names when exporting images | Output filenames are generated, never derived from document content; folder names sanitised | Yes — asserted with a crafted DOCX |
| Malformed PDFs, DOCX, PPTX, XLSX crashing the parser | Every parse failure is caught and converted into a typed, presentable error; the batch continues | Yes — 7 malformed-container cases |
| Extension mismatch (a PNG named `.pdf`) | Content-based type detection; safe failure otherwise | Yes |
| Resource exhaustion on very large files | Page-count and pixel ceilings; memory measured flat at ~620 MB regardless of document length | Yes |
| Encrypted documents | Detected explicitly and reported as password-protected | Yes |
| Macro / active content in Office files | **Never executed.** Office files are read as ZIP/XML data. No Office automation, no COM, no macro interpreter is involved. | By design |
| Data exfiltration by a compromised dependency | Egress guard blocks all outbound connections regardless of origin | Yes |
| Malicious content reaching a log | No file names, paths or content are ever logged | Yes — build gate |

**Attack surface.** The application listens on no port, opens no socket, exposes no IPC endpoint,
and has no update mechanism. Its only inputs are files the user explicitly selects.

---

## 7. Build reproducibility and provenance

- **Pinned dependencies.** `build/requirements.lock` — 57 packages at exact versions. The
  environment is verified against it during the build.
- **Pinned models.** Four OCR models with recorded SHA-256 hashes
  (`resources/models/MANIFEST.json`), verified at build time; a mismatch fails the build.
- **Gated build.** `tools/build_release.py` runs the full test suite and then self-checks the
  frozen artefact. **If any gate fails, no installer is produced.**
- **Recorded provenance.** Each release records the installer's SHA-256 in a build report.
- **Separation of build tooling.** Test and packaging tools (`pytest`, `PyInstaller`, `fpdf2`) are
  listed separately in `build/requirements-dev.txt` and are excluded from both the product and the
  SBOM.

Released build 0.1.0: installer SHA-256 recorded in `release/BUILD_REPORT-0.1.0.md`.

### 7.1 Code signing — outstanding

**The current installer is unsigned.** This is the principal deployment risk and is unresolved at
the time of writing. PyInstaller output is a known source of antivirus false positives, and an
unsigned executable is likely to be blocked by application-control policy. We are seeking either
a code-signing certificate or an agreed allow-listing route.

If **hash-based allow-listing** is chosen, note that every rebuild changes the hash and would
require re-approval; the release cadence should then be deliberately infrequent.

---

## 8. Support, patching and vulnerability response

| Topic | Position |
|---|---|
| Vulnerability monitoring | The pinned dependency set is checked periodically against advisory databases. The SBOM makes this mechanical. |
| Assessment | A vulnerability is assessed for *reachability* in this application. Many CVEs in bundled libraries affect code paths this product never executes — notably anything network-facing, since no network code runs. |
| Patching | Where warranted, dependencies are updated, the full gated build is re-run, and a new release is issued through the same approval route. |
| Versioning | Semantic versioning. Each release carries its own SBOM, build report and installer hash. |
| Auto-update | **None, deliberately.** The application never contacts an update server. Updates are distributed through the approved channel only. |
| Support model | Internally maintained. Source, build tooling and documentation are self-contained, so the product is not dependent on any single individual. |

---

## 9. Known limitations — stated plainly

Stating these is more useful than claiming completeness.

- **Diagram structure is not recovered.** Text labels inside a flowchart or org chart are
  extracted; the relationships expressed by arrows and containment are not. This is deliberate:
  recovering them would require a generative vision model, which would *infer* connections that
  may not exist. **This product contains no generative model and infers nothing — every character
  in the output originates in the source document.**
- **SmartArt** in PowerPoint is not extracted by the upstream library.
- **Visio (`.vsdx`)** is not supported.
- **Complex PDF layouts** — multi-column text, nested tables — convert imperfectly. This is
  inherent to text-layer extraction.
- **OCR accuracy varies** with scan quality. OCR-derived content is marked in the output by
  default so it can be distinguished from extracted text.
- **OCR is slow** — roughly one second per page per core. A 500-page scan takes several minutes.
- **Audio files are not supported**, and images yield OCR text rather than EXIF metadata. Both
  follow from declining to bundle ExifTool, which is GPL-licensed and has a documented history of
  remote-code-execution vulnerabilities.
- **Password-protected files** cannot be converted; this is detected and reported clearly.
- **Markdown is a lossy target.** Precise formatting, embedded objects and layout are not
  preserved.
