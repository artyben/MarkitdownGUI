"""Values shared across the interface modules.

The conversion worker runs on a separate thread and communicates with the interface through the
event types declared here. Each event is a distinct type rather than a tagged dictionary, so the
handler is exhaustive and the payload of each event is checked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from ..engine.advisor import Advice, Recommendation

#: Window and dialog title.
APP_TITLE = "MarkItDown GUI"

#: Wording shown for each image-handling mode. The stored value remains machine-readable, so a
#: settings file survives any rewording of the interface.
IMAGE_MODE_LABELS: dict[str, str] = {
    "placeholder": "Replace with a placeholder",
    "inline": "Keep inline in the Markdown (large files)",
    "export": "Export to a folder alongside the Markdown",
}

#: Reverse of :data:`IMAGE_MODE_LABELS`, for reading the selection back.
IMAGE_MODE_VALUES: dict[str, str] = {label: value for value, label in IMAGE_MODE_LABELS.items()}


class ItemStatus(Enum):
    """State of one file in the queue."""

    PENDING = "Pending"
    RUNNING = "Converting…"
    DONE = "Converted"
    FAILED = "Failed"
    SKIPPED = "Skipped"
    CANCELLED = "Cancelled"


@dataclass
class QueueItem:
    """One file in the conversion queue."""

    #: Source file.
    path: Path
    #: Current state.
    status: ItemStatus = ItemStatus.PENDING
    #: Reason for the current state, shown beside it.
    detail: str = ""
    #: Path written, once conversion has succeeded.
    output: Path | None = None
    #: Converted Markdown, held in memory for the preview pane only. It is written nowhere
    #: except the output file.
    markdown: str = ""
    #: Whether this file will be converted. False for unsupported files, which are listed so
    #: that their exclusion is visible.
    convertible: bool = True


@dataclass(frozen=True)
class EstimateReady:
    """A background estimate has completed."""

    #: Sequence number of the request, so a stale result can be discarded.
    sequence: int
    #: Text to display, empty if the estimate failed.
    text: str


@dataclass(frozen=True)
class FileStarted:
    """Conversion of one file has begun."""

    index: int
    position: int
    total: int


@dataclass(frozen=True)
class FileProgress:
    """Progress within the file currently being converted."""

    index: int
    stage: str
    current: int
    #: Total units of work, or 0 when indeterminate.
    total: int


@dataclass(frozen=True)
class FileConverted:
    """One file converted successfully."""

    index: int
    markdown: str
    #: Path written, or None if an existing file was left in place by the collision policy.
    output: Path | None
    notes: list[str] = field(default_factory=list)
    position: int = 0
    total: int = 0
    #: Seconds the conversion took, and what the estimator predicted at the reference rates.
    #: Compared afterwards to keep estimates honest on this machine.
    seconds: float = 0.0
    predicted_seconds: float = 0.0
    #: Whether recognition contributed, which decides which factor the observation updates.
    used_ocr: bool = False


@dataclass(frozen=True)
class FileFailed:
    """One file could not be converted."""

    index: int
    message: str
    position: int
    total: int


@dataclass(frozen=True)
class FileCancelled:
    """One file was not converted because the batch was cancelled."""

    index: int


@dataclass(frozen=True)
class AnalysisProgress:
    """One document has been examined during an analysis."""

    completed: int
    total: int
    name: str


@dataclass(frozen=True)
class AnalysisFinished:
    """An analysis has ended, whether by completion or cancellation."""

    #: One piece of advice per document examined.
    advices: list[Advice] = field(default_factory=list)
    #: The single recommendation covering the whole batch, which is what Apply would set.
    combined: Recommendation | None = None
    cancelled: bool = False


@dataclass(frozen=True)
class BatchFinished:
    """The batch has ended, whether by completion or cancellation."""

    completed: int
    failed: int
    total: int
    cancelled: bool


#: Any message the worker may send to the interface.
ConversionEvent = (
    EstimateReady
    | AnalysisProgress
    | AnalysisFinished
    | FileStarted
    | FileProgress
    | FileConverted
    | FileFailed
    | FileCancelled
    | BatchFinished
)
