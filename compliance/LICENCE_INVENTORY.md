# Licence Inventory — Runtime Components

**Generated:** 4 August 2026 · **Python:** 3.12.10 · **Packages:** 57
**Source:** `pip-licenses` run against the pinned build environment. Lockfile: `build/requirements.lock`.

> **Headline finding: every runtime component is under a permissive or weak-copyleft licence.
> There is no GPL, AGPL, or other strong-copyleft component in the distributed application.**

---

## 1. Summary by licence family

| Family | Count | Obligation on us |
|---|---|---|
| MIT / MIT-0 / MIT-CMU | 20 | Retain notice |
| BSD (2/3-clause and variants) | 22 | Retain notice |
| Apache-2.0 | 10 | Retain notice + NOTICE file if present |
| PSF / Python Software Foundation | 2 | Retain notice |
| MPL-2.0 (weak, file-level) | 2 | Retain notice — see §3 |
| **Strong copyleft (GPL/AGPL/LGPL)** | **0** | **None** |

All obligations are discharged by shipping the collected licence texts with the application:
they are collected into `resources/licences/` and installed in the `_internal\licences` folder of
the installation directory, indexed by `THIRD-PARTY-NOTICES.md`.

**Correction, 3 November 2026.** This previously said the texts were also surfaced through an
**About → Licences** dialog. No such dialog exists. And until 0.4.2 the shipped index also listed
the build and test tooling installed alongside the runtime, naming 100 components in 0.4.1 where
57 ship; it now lists exactly the lockfile's 57, plus PyInstaller for its embedded bootloader.

---

## 2. Key components

| Component | Version | Licence | Role |
|---|---|---|---|
| markitdown | 0.1.7 | MIT (© Microsoft) | Core conversion |
| rapidocr | 3.9.2 | Apache-2.0 | OCR engine |
| rapid_table | 3.0.2 | Apache-2.0 | Table-structure recognition |
| onnxruntime | 1.20.1 | MIT (© Microsoft) | ML inference |
| pypdfium2 | 5.12.1 | BSD-3-Clause / Apache-2.0 | PDF rasterisation |
| pdfplumber | 0.11.10 | MIT | PDF text/layout |
| pdfminer.six | 20260107 | MIT | PDF text extraction |
| magika | 0.6.3 | Apache-2.0 (© Google) | File-type detection |
| pandas | 3.0.5 | BSD-3-Clause | Spreadsheet tabulation |
| python-pptx | 1.0.2 | MIT | PPTX parsing |
| mammoth | 1.11.0 | BSD-2-Clause | DOCX conversion |
| lxml | 6.1.1 | BSD-3-Clause | XML/HTML |
| openpyxl | 3.1.5 | MIT | XLSX |
| xlrd | 2.0.2 | BSD | Legacy XLS |
| olefile | 0.47 | BSD | Outlook `.msg` |
| defusedxml | 0.7.1 | PSF | Hardened XML parsing |
| Pillow | 12.3.0 | MIT-CMU (HPND) | Imaging |
| opencv-python | 5.0.0.93 | Apache-2.0 | OCR pre-processing |
| numpy | 2.5.1 | BSD-3-Clause + others | Numerics |

Full 57-row table: `build/licences_full.md`.

---

## 3. Items warranting explicit explanation

Three components carry licences that commonly prompt a question in review. Each is analysed
below.

### 3.1 certifi 2026.7.22 — MPL-2.0

MPL-2.0 is **file-level weak copyleft**: obligations attach only to *modified* MPL-licensed files.
certifi is redistributed entirely unmodified, so the sole obligation is notice retention.

Note additionally that certifi is a **CA certificate trust store**. It is present only as a
transitive dependency of `requests`, and this application makes no network connections at all
(see specification §9.1). It is inert in this product.

### 3.2 tqdm 4.70.0 — MPL-2.0 AND MIT

Dual-licensed. May be taken under MIT. Redistributed unmodified either way; notice retention only.
Used internally by RapidOCR for progress reporting; not surfaced in the interface.

### 3.3 PyInstaller — GPL-2.0 with bootloader exception *(build tool, not yet installed)*

PyInstaller is a build tool and is not redistributed as part of the product. The only
PyInstaller-authored code inside the executable is the bootloader, which carries an explicit
exception permitting distribution of applications under any licence, including proprietary and
closed-source. No copyleft obligation attaches to this application.

Inno Setup, used to build the installer, is under a modified-BSD licence and is likewise a build
tool rather than a redistributed component.

---

## 4. Licences excluded from consideration

| Rejected | Licence | Reason | Chosen instead |
|---|---|---|---|
| PyMuPDF / `fitz` | **AGPL-3.0** | Source-disclosure obligations incompatible with distributing an internal corporate application. It is the most common PDF rasterisation library, so the substitution is a deliberate one. | `pypdfium2` (BSD-3/Apache-2.0) |
| Surya OCR | **GPL-3.0** + separate commercial licence | Copyleft; a commercial licence would be required. Technically strong, but excluded on licensing. | RapidOCR (Apache-2.0) |
| EasyOCR | Apache-2.0 | Licence acceptable, but PyTorch dependency adds ~2 GB. Rejected on size, not licensing. | RapidOCR |

---

## 5. OCR model provenance

Models are pre-bundled at build time and never downloaded at runtime (specification §9.1.4).
Verified present in the build environment at `site-packages/rapidocr/models/`.

| Model | Size | SHA-256 |
|---|---|---|
| `PP-OCRv6_det_small.onnx` (text detection) | 9.5 MB | `090F04ABCD9D9A7498BC4EBF677E4CB9BDCE1FE4197DDB7E529F1EF44E1FF94F` |
| `PP-OCRv6_rec_small.onnx` (text recognition) | 20.3 MB | `6F327246B50388F3C176AE304BD95767EA6DC0C9AE92153EF8CBE210B3C14884` |
| `ch_ppocr_mobile_v2.0_cls_mobile.onnx` (orientation) | 0.6 MB | `E47ACEDF663230F8863FF1AB0E64DD2D82B838FCEB5957146DAB185A89D6215C` |

**Total: 30.4 MB.** All models are Apache-2.0 (PP-OCR, from the PaddleOCR project). Hashes are
verified during the build; a mismatch fails the build.

---

## 6. Verification

- **Functional check, 4 Aug 2026:** OCR engine constructed in 0.4 s and correctly recognised
  synthetic test text at 0.99996 confidence in 0.6 s, using ONNX Runtime on CPU.
- **Confirmed:** all three models resolve from local disk with no network access required once
  present.
- A machine-readable **CycloneDX SBOM** is generated at build time and is the authoritative record
  supplied to compliance; this document is the human-readable summary.
