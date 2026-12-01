"""Join subtitle cues with evidence frames or audio samples by presentation time."""
from bisect import bisect_left, bisect_right
from fractions import Fraction
from math import ceil


def timed_cues(observations):
    for cue in observations:
        start, end = cue.presentation_interval()
        if start is not None and end is not None and start < end:
            yield start, end, cue


def correlate_subtitles(result, observations):
    """Yield detection IDs and cues present in their representative evidence frame.

    Both inputs must come from the same source. The half-open interval of a
    cue comes from its packet clock and display offsets. Missing clocks are
    excluded from the join while the caller retains the original inputs.
    """
    frames = []
    for detection in result["detections"]:
        pts, base = detection.get("pts"), detection.get("time_base")
        if pts is not None and base is not None:
            frames.append((pts * Fraction(base), detection["id"]))
    frames.sort()
    times = [stamp for stamp, _ in frames]

    for start, end, cue in timed_cues(observations):
        first = bisect_left(times, start)
        last = bisect_left(times, end, lo=first)
        for index in range(first, last):
            yield frames[index][1], cue


def correlate_audio_subtitles(blocks, observations):
    """Yield cue, original audio block and the slice of samples inside the cue.

    A sample belongs to the half-open cue interval when its start time falls
    inside it. The caller supplies both streams from the same source.
    """
    intervals = sorted(timed_cues(observations), key=lambda interval: interval[0])
    if not intervals:
        return
    starts = [start for start, _, _ in intervals]
    latest = intervals[0][1]
    ends = []
    for _, end, _ in intervals:
        latest = max(latest, end)
        ends.append(latest)

    for block in blocks:
        start, end = block.presentation_interval()
        if start is None or end is None or start >= end:
            continue
        first = bisect_right(ends, start)
        last = bisect_left(starts, end, lo=first)
        rate = block.frame.sample_rate
        for index in range(first, last):
            cue_start, cue_end, cue = intervals[index]
            begin = max(0, ceil((cue_start - start) * rate))
            finish = min(block.frame.samples, ceil((cue_end - start) * rate))
            if begin < finish:
                yield cue, block, slice(begin, finish)
