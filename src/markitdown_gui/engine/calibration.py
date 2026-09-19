"""Adjustment of duration estimates to the machine they are running on.

The rates the estimator works from were measured on one desktop. A corporate laptop is slower,
and by a margin that is neither constant nor predictable from its specification: sustained clock
under a thermal limit, real-time virus scanning of every file written, and a synchronising output
folder all affect it, and none of them appear in a processor model number.

Rather than infer a machine's speed from what it claims to be, this measures what it actually
did. After each conversion the predicted duration is compared with the real one, and the ratio is
folded into a factor held in the user's settings. The first estimate on a new machine uses the
reference rates and may be wrong by a factor of two or three; every estimate after that is
corrected by what that machine has been observed to do.

Recognition and text extraction are tracked separately because they scale differently: extraction
runs on one core, while recognition is parallelised internally by the inference runtime and so
depends on how many cores there are.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Weight given to the newest observation. Low enough that one unusual document does not move the
#: estimate far, high enough that a machine's true speed is reached within a handful of files.
SMOOTHING = 0.3

#: Bounds on the factor. A machine ten times slower than the reference is possible; a hundred
#: times is a measurement error, and clamping keeps one bad reading from ruining every estimate
#: that follows.
MIN_FACTOR = 0.2
MAX_FACTOR = 10.0

#: Shortest predicted duration worth learning from, in seconds. Below this the measurement is
#: mostly process start-up and says nothing about throughput.
MIN_OBSERVATION_SECONDS = 3.0


@dataclass(frozen=True)
class Calibration:
    """How much slower this machine is than the one the rates were measured on.

    A factor of 1.0 means the reference machine. A factor of 2.5 means estimates should be two
    and a half times longer than the reference rates suggest.
    """

    #: Factor for work that is text extraction only.
    text: float = 1.0
    #: Factor for work involving recognition.
    recognition: float = 1.0

    @property
    def is_default(self) -> bool:
        """Return whether nothing has been learned yet."""
        return self.text == 1.0 and self.recognition == 1.0


def factor_for(calibration: Calibration, *, used_ocr: bool) -> float:
    """Return the factor that applies to a piece of work.

    Args:
        calibration: What has been learned about this machine.
        used_ocr: Whether the work involves recognition.

    Returns:
        The multiplier to apply to a reference estimate.
    """
    return calibration.recognition if used_ocr else calibration.text


def apply(seconds: float, calibration: Calibration, *, used_ocr: bool) -> float:
    """Scale a reference estimate to this machine.

    Args:
        seconds: Predicted duration at the reference rates.
        calibration: What has been learned about this machine.
        used_ocr: Whether the work involves recognition.

    Returns:
        The adjusted prediction.
    """
    return seconds * factor_for(calibration, used_ocr=used_ocr)


def observe(
    calibration: Calibration, *, predicted: float, actual: float, used_ocr: bool
) -> Calibration:
    """Fold one completed conversion into the calibration.

    Args:
        calibration: What has been learned so far.
        predicted: What the estimator said, at the reference rates and before scaling.
        actual: What it took.
        used_ocr: Whether the work involved recognition.

    Returns:
        The updated calibration. Returned unchanged when the observation is too short, or the
        prediction was zero, to be worth learning from.
    """
    if predicted < MIN_OBSERVATION_SECONDS or actual <= 0:
        return calibration

    observed = max(MIN_FACTOR, min(MAX_FACTOR, actual / predicted))
    current = factor_for(calibration, used_ocr=used_ocr)
    updated = max(MIN_FACTOR, min(MAX_FACTOR, current * (1 - SMOOTHING) + observed * SMOOTHING))

    if used_ocr:
        return Calibration(text=calibration.text, recognition=updated)
    return Calibration(text=updated, recognition=calibration.recognition)


def describe(calibration: Calibration) -> str:
    """Return a short statement of what has been learned, for display.

    Returns:
        A sentence, or an empty string when nothing has been learned and the estimate is still
        the reference one.
    """
    if calibration.is_default:
        return "Estimates are approximate until a conversion has completed on this machine."
    slower = max(calibration.text, calibration.recognition)
    if slower >= 1.25:
        return f"Estimates are adjusted for this machine, which runs about {slower:.1f}x slower."
    if slower <= 0.8:
        return "Estimates are adjusted for this machine, which runs faster than the reference."
    return "Estimates are adjusted to this machine."
