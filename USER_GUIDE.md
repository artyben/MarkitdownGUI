# MarkItDown GUI — User Guide

Converts documents into Markdown so AI tools can read them properly.

Everything happens on your computer. Your files are never uploaded anywhere.

---

## Installing

Run the installer — **MarkItDownGUI-*version*-Setup.exe** — and follow the prompts.

You do not need administrator rights. It installs into your own user profile and takes about
315 MB. When it finishes, you will find **MarkItDown GUI** in your Start Menu.

---

## Converting your first document

1. **Add your files.** Click **Add files…** for individual documents, or **Add folder…** to
   convert everything in a folder at once.

   Every file is listed. Anything that cannot be converted — an audio file, an unsupported format,
   an empty file — is shown greyed out with the reason, so nothing is skipped silently.

2. **Choose where the results go.** Click **Change…** next to *Output folder*. This must be set
   before you can convert.

3. **Check the estimate.** Underneath, the application tells you roughly how long the job will
   take, for example *"Estimated conversion time: about 4 minutes for 12 files (86 pages,
   31 needing OCR)"*.

4. **Click CONVERT.**

Each file appears in the right-hand pane as it finishes, and a `.md` file of the same name is
written to your output folder. Click any completed file in the list to view it again.

---

## The options

### Enable OCR

**Leave this on unless you have a reason not to.**

OCR ("optical character recognition") reads text from scans and pictures. Without it, a scanned
document — a PDF that is really a photograph of a page — converts to an empty file, because there
is no text in it to extract.

- **Auto** *(recommended)* — reads text normally, and only uses OCR where there is no text to
  read. Fast, and it never makes ordinary documents worse.
- **Force** — uses OCR on every page, ignoring any text already present. Only useful for the
  occasional PDF whose built-in text is garbled or produces nonsense. It is considerably slower.

### Recognise tables in images

Turns a picture of a table — a scanned form, a screenshot of a spreadsheet — into a real Markdown
table rather than a jumble of words. Leave on.

### Mark OCR-extracted content

Labels the parts of the output that came from OCR rather than from the document's own text:

```markdown
<!-- ocr:begin page=4 -->
> **[Page 4 — OCR extracted text]**
>
> Invoice number: INV-2026-0847
<!-- ocr:end -->
```

Worth keeping on. OCR occasionally misreads a character on a poor scan, and these markers show
which parts to double-check.

### Images

Three choices for what happens to pictures found in real-world documents:

- **Replace with a placeholder** *(default)* — the picture is read for its text, then dropped,
  leaving a short marker. Smallest output.
- **Keep inline in the Markdown** — the picture is embedded in the `.md` itself. Faithful, but a
  slide deck with a dozen screenshots can run to tens of megabytes.
- **Export to a folder alongside the Markdown** — the pictures are saved as ordinary image files
  next to the Markdown, and the Markdown points at them.

**Export is the option to choose if you are feeding diagrams to an AI tool.** The tool reads the
Markdown *and* can look at the pictures, so a flowchart arrives as a flowchart rather than as a
list of the words inside it.

You get a folder beside each converted file:

```
Quarterly Report.md
Quarterly Report_images\
    p004-fig01.png
    p007-fig01.jpg
```

Keep the `.md` and its `_images` folder together — move, zip or upload them as a pair and the
links keep working.

Two extra choices appear when you select export:

- **Also export whole scanned pages as images** — saves a full picture of every scanned page. Off
  by default, because a 500-page scan produces well over a gigabyte. Useful when you want the
  page exactly as it looks.
- **Also detect and export vector diagrams (experimental)** — some diagrams are drawn as shapes
  rather than stored as pictures, and are invisible to the normal export. This tries to find and
  save them too. It is experimental: it may occasionally save a table border or a page rule by
  mistake. Try it on real-world documents and turn it off if the results are noisy.

Documents with no pictures produce no folder, so your output stays tidy. A picture repeated
throughout a document — a logo on every slide — is saved once, not fifty times.

### If a file already exists

- **rename** *(default)* — writes `report (2).md`, keeping the original
- **overwrite** — replaces it
- **skip** — leaves the existing file alone

---

## While it is running

The controls lock so nothing changes mid-job. Two progress bars appear:

- the **top bar** shows progress through the current document, page by page
- the **bottom bar** shows progress through the whole batch, and only appears when you have
  more than one file

**Cancel** stops the job. **Files already converted are kept** — cancelling never throws away work
that has finished. Anything not yet reached is marked *Cancelled* in the list.

---

## How long it takes

| What you are converting | Roughly |
|---|---|
| An ordinary 20-page report | A few seconds |
| A 300-page report with real text | Under a minute |
| A 50-page scanned document | A few minutes |
| A 500-page scanned document | Twenty minutes or more |

OCR is the slow part, at about a second per page. Documents that already contain text convert
almost instantly. If a job is going to be long, start it and leave it — you can cancel at any
point and keep whatever has finished.

---

## What it can convert

PDF · Word (`.docx`) · PowerPoint (`.pptx`) · Excel (`.xlsx`, `.xls`) · Outlook messages (`.msg`) ·
EPub · HTML · XML and RSS · Jupyter notebooks (`.ipynb`) · CSV · JSON · plain text · ZIP archives ·
images (`.png`, `.jpg`, `.tiff`, `.bmp`, `.gif`)

**Not supported:** audio and video files, Visio drawings, and anything password-protected.

---

## Things to expect

**Charts in PowerPoint come out as tables.** A bar chart becomes a table of its underlying
numbers, which is usually more useful to an AI tool than the picture was.

**Diagrams give you the words, not the shape.** In a flowchart, the text in each box is extracted,
but the arrows between them are not. The tool will never invent a connection that is not in your
document — it only reports what it can actually read.

**Complex layouts are imperfect.** Multi-column pages and heavily nested tables do not always come
out in a sensible order. This is a limitation of reading PDFs, not a fault you can configure away.

**Markdown is a simplified format.** Fonts, colours, precise positioning and embedded objects are
not preserved. The text and structure are what carry over.

---

## If something goes wrong

| Message | What it means |
|---|---|
| *This PDF appears to be a scan with no text layer.* | Turn on **Enable OCR** and convert again. |
| *The file is password-protected and cannot be opened.* | Remove the password in the original application first. |
| *The file is damaged or could not be read.* | The file is corrupt. Try opening it in its own application. |
| *No text could be extracted from this file.* | The document is genuinely empty, or contains only pictures with no readable text. |
| *This file type is not supported.* | See the supported list above. |
| *The converted file could not be written.* | Choose an output folder you have permission to write to. |

One file failing never stops the rest of the batch.

**Nothing appears to happen when converting a large scan.** Check the progress bar — OCR on a long
document takes minutes. The page counter shows it is working.

---

## Your privacy

- **Nothing leaves your computer.** The application makes no internet connections at all.
- **Your files are not copied or stored.** They are read, converted, and the result is written
  where you chose. Nothing else is kept.
- **No history is recorded.** There is no list of files you have converted, and file names are
  never written to any log.
- **Nothing is installed system-wide.** Everything lives in your own user profile and can be
  removed from *Settings → Apps*.
