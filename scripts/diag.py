"""Shared session log, wav output and click detection."""

import sys
import time
import wave

import numpy as np


def log(folder, source, text):
    """Append timestamped lines to the session's events.log."""
    now = time.time()
    stamp = (
        time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03}"
    )
    with (folder / "events.log").open("a", encoding="utf-8") as f:
        f.writelines(f"{stamp} {source}: {line}\n" for line in text.splitlines())


class Tee:
    """stdout that also goes to the session log."""

    def __init__(self, folder, source):
        self.folder, self.source, self.out, self.partial = (
            folder,
            source,
            sys.stdout,
            "",
        )

    def write(self, text):
        self.out.write(text)
        *lines, self.partial = (self.partial + text).split("\n")
        if lines:
            log(self.folder, self.source, "\n".join(lines))
        return len(text)

    def flush(self):
        self.out.flush()


def save_wav(path, data, rate):
    """data: float array, (frames, channels)."""
    with wave.open(str(path), "wb") as f:
        f.setparams((data.shape[1], 2, rate, 0, "NONE", ""))
        f.writeframes((np.clip(data, -1, 1) * 32767).astype(np.int16).tobytes())


def clicks(data, rate, ratio=12.0, floor=0.02):
    """Times (s) of sudden jumps far above the local level; drum hits may count."""
    jump = np.abs(np.diff(data.mean(axis=1), 2))
    block = rate // 5
    found = []
    for start in range(0, len(jump), block):
        part = jump[start : start + block]
        limit = max(floor, ratio * float(np.sqrt(np.median(part**2))))
        for i in np.flatnonzero(part > limit):
            at = (start + i) / rate
            if not found or at - found[-1] > 0.1:
                found.append(at)
    return found


def report(folder, source, name, data, rate):
    """Save a capture and log where its clicks are."""
    save_wav(folder / name, data, rate)
    times = [at - len(data) / rate for at in clicks(data, rate)]
    shown = ", ".join(f"{t:.2f}" for t in times[-12:])
    peak = float(np.abs(data).max())
    log(
        folder,
        source,
        f"{name}: peak {peak:.3f}, {len(times)} clicks; last (s from end) {shown}",
    )
    return peak
