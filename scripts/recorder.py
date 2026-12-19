"""Subprocess: keep the last 30 s from the microphone; save on each mark.

usage: recorder.py SESSION_DIR; reads mark names from stdin, exits at EOF.
"""

import signal
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd
from diag import log, report

RATE = 48000
BLOCK = RATE // 10
SECONDS = 30


def main(folder):
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # parent closes stdin
    blocks = deque(maxlen=SECONDS * RATE // BLOCK)
    overflows = [0]

    def heard(data, frames, info, status):
        overflows[0] += bool(status.input_overflow)
        blocks.append(data.copy())

    with sd.InputStream(RATE, channels=1, blocksize=BLOCK, callback=heard):
        log(folder, "mic", f"recording from {sd.query_devices(kind='input')['name']}")
        for line in sys.stdin:
            time.sleep(1)  # catch the tail of the sound
            if not blocks:
                log(folder, "mic", "no audio captured")
                continue
            name = f"{line.strip()}-mic.wav"
            if not report(folder, "mic", name, np.concatenate(list(blocks)), RATE):
                log(folder, "mic", "silent capture; allow microphone access")
            if overflows[0]:
                log(folder, "mic", f"input overflows: {overflows[0]}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
