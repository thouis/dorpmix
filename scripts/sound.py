"""Render card parts to loops from midisong, MIDI and fusion patch; play the mix."""

import random
import re
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import mido
import numpy as np
import sounddevice as sd
from mix import Master, path

AUDIO = Path(__file__).resolve().parent.parent / "content/audio_unpacked"
SR = 48000  # speaker rate; no realtime resampling
FADE = SR // 200
BOOST = 10 ** (1.5 / 20)  # newest card
STEP_BARS = 1  # spacing of handover steps
XFADE = SR * 30 // 1000  # smooths every change of loop


def parse(path):
    """S-expression file to nested lists."""
    stack = [[]]
    for t in re.findall(r'"[^"]*"|[()]|[^\s()"]+', path.read_text(errors="replace")):
        if t == "(":
            stack.append([])
        elif t == ")":
            node = stack.pop()
            stack[-1].append(node)
        else:
            stack[-1].append(t.strip('"'))
    return stack[0]


def find(node, head):
    """All sublists starting with head."""
    for child in node:
        if isinstance(child, list):
            if child[:1] == [head]:
                yield child
            yield from find(child, head)


def value(node, key, default=0.0):
    n = next(find(node, key), None)
    return float(n[1]) if n else default


def variant(folder, part, mode):
    """Best midisong for a part and mode."""
    tag = {"minor": "_min", "major": "_maj"}.get(mode.lower(), "")

    def score(p):
        name = p.stem.lower()
        s = 10 * (f"_{part}" in name)
        if tag and name.endswith(("_min", "_maj")):
            s += 5 if name.endswith(tag) else -5
        return s, -len(name)

    return max(folder.glob("*.midisong"), key=score)


def ffmpeg(args, data=None):
    cmd = ["ffmpeg", "-v", "error", *args, "-f", "f32le", "-ac", "2", "-ar", str(SR)]
    out = subprocess.run([*cmd, "-"], input=data, capture_output=True, check=True)
    return np.frombuffer(out.stdout, np.float32).reshape(-1, 2)


@lru_cache(maxsize=48)
def sample(path):
    return ffmpeg(["-i", str(path)])


@lru_cache(maxsize=24)
def stretched(path, orig, tempo, semis, formant):
    """Sample moved from orig to tempo BPM and shifted by semis (Rubber Band)."""
    if orig == tempo and not semis:
        return sample(path)
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp, "in.wav"), Path(tmp, "out.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-i", path, src], check=True)
        cmd = ["rubberband", "-q", "--tempo", f"{orig}:{tempo}", "--pitch", str(semis)]
        cmd += ["-F"] if formant else []
        subprocess.run([*cmd, src, dst], check=True, capture_output=True)
        return ffmpeg(["-i", str(dst)])


def resample(data, step):
    at = np.arange(0, len(data) - 1, step)
    x = np.arange(len(data))
    return np.stack([np.interp(at, x, data[:, c]) for c in (0, 1)], 1)


def notes(path):
    """(note, velocity, on beat, off beat) list and loop length in beats."""
    mid = mido.MidiFile(path)
    tick, held, out = 0, {}, []
    for m in mido.merge_tracks(mid.tracks):
        tick += m.time
        if m.type not in ("note_on", "note_off"):
            continue
        beat = tick / mid.ticks_per_beat
        if m.note in held:
            on, vel = held.pop(m.note)
            out.append((m.note, vel, on, beat))
        if m.type == "note_on" and m.velocity:
            held[m.note] = beat, m.velocity
    length = round(tick / mid.ticks_per_beat)
    out += [(n, vel, on, length) for n, (on, vel) in held.items()]
    return out, length


def fit(events, beats, bars):
    """Apply the card's loop length, widened if notes start beyond it."""
    if bars <= 0:
        return events, beats
    last = max((on for _, _, on, _ in events), default=0) / 4
    for b in (8, 16, 32):
        if bars < b and last >= bars:
            bars = b
    end = bars * 4
    return [(n, v, on, min(off, end)) for n, v, on, off in events if on < end], end


@lru_cache(maxsize=24)
def render(audio, part, mode, tempo, semis, formant, bars):
    folder = AUDIO / audio / audio
    song = parse(variant(folder, part, mode))
    midi = folder / next(find(song, "midi_path"))[1]
    patch_path = folder / next(find(song, "patch"))[1]
    patch = parse(patch_path)
    zones = list(find(patch, "keyzone"))
    gain_db = next((float(n[1]) for n in patch if n[:1] == ["volume"]), 0.0)
    layered = any(n[1:] == ["layers"] for n in find(patch, "layer_select_mode"))
    events, beats = fit(*notes(midi), bars)
    spb = SR * 60 / tempo
    loop = np.zeros((round(beats * spb), 2), np.float32)
    for note, vel, on, off in events:
        hits = [
            z
            for z in zones
            if value(z, "min_note") <= note <= value(z, "max_note", 127)
            and value(z, "min_velocity") <= vel <= value(z, "max_velocity", 127)
            and not value(z, "is_note_off_zone")
        ]
        if hits and not layered:
            hits = [random.choice(hits)]
        for z in hits:
            rel = next(find(z, "sample_path"))[1]
            path = str((patch_path.parent / rel).resolve().with_suffix(".ogg"))
            unpitched = value(z, "unpitched")
            pitch = 0 if unpitched else note - value(z, "root_note", 60) + semis
            pitch += value(z, "fine_tune") / 100
            sync = value(z, "sync_tempo")
            orig = value(z, "orig_tempo", 120)
            if sync and value(z, "maintain_time"):  # stretch, keep pitch
                keep = formant and bool(value(z, "maintain_formant"))
                data = stretched(path, orig, tempo, pitch, keep)
            else:  # tape-style
                step = (tempo / orig if sync else 1) * 2 ** (pitch / 12)
                data = sample(path) if step == 1 else resample(sample(path), step)
            n = min(len(data), round((off - on) * spb))
            data = data[:n] * 10 ** ((gain_db + value(z, "volume")) / 20)
            if value(z, "velocity_to_volume"):
                data = data * (vel / 127)
            fade = min(FADE, n)
            attack = min(FADE // 5, n)  # 1 ms, keeps drum transients
            data[:attack] *= np.linspace(0, 1, attack)[:, None]
            data[n - fade :] *= np.linspace(1, 0, fade)[:, None]
            np.add.at(loop, (round(on * spb) + np.arange(n)) % len(loop), data)
    return loop


def take(loop, start, frames):
    """frames of loop from start, wrapping; a view when it does not wrap."""
    at = start % len(loop)
    if at + frames <= len(loop):
        return loop[at : at + frames]
    return loop.take(np.arange(at, at + frames), axis=0, mode="wrap")


def soft_clip(out, knee=0.7):
    """Bend samples above knee smoothly toward 1, per sample."""
    over = np.abs(out) > knee
    x = out[over]
    room = 1 - knee
    out[over] = np.sign(x) * (knee + room * np.tanh((np.abs(x) - knee) / room))


class Player:
    """All voices share one clock; changes swap in together on a bar line."""

    def __init__(self, stream=True):
        self.master = Master()
        self.voices = {}  # (slot, part, audio) -> loop
        self.wanted = {}
        self.clock = 0
        self.tempo = 120.0
        self.pending = None  # (voices, swap frame, tempo, state)
        self.generation = 0
        self.heard = None  # (tempo, key, mode) now sounding
        self.underruns = 0
        self.late = 0  # callbacks that overran or arrived with a gap
        self.last_dac = None
        self.record = deque(maxlen=600)  # recent output blocks
        self.targets = {}  # vocal key -> gain
        self.gains = {}  # vocal key -> current gain
        self.fading = []  # [key, loop, position, frames left, fade length]
        self.fresh = None  # slot awaiting its boost
        self.boosts = []  # [slot, frames elapsed, end frame]
        self.entering = {}  # key -> frames faded in
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(1)
        if stream:
            self.stream = sd.OutputStream(
                SR, channels=2, blocksize=4800, latency=0.4, callback=self.callback
            )
            self.stream.start()

    def set(self, cards):
        """cards: {slot: card row} that play."""
        wanted = self.master.update(cards)
        if wanted == self.wanted:
            return
        goal = self.master.state
        print("mix:    ", self.master, flush=True)
        with self.lock:
            added = wanted.keys() - self.wanted.keys()
            if added:
                self.fresh = max(k[0] for k in added)
            self.wanted = wanted
            vocals = self.master.vocals()
            self.targets = {k: 1.0 if i == 0 else 0.5 for i, k in enumerate(vocals)}
            self.generation += 1
            self.pending = None
            # removed parts fade to the end of the next bar
            bar = SR * 240 / self.tempo
            left = round((self.clock // bar + 2) * bar) - self.clock
            for k in self.voices.keys() - wanted.keys():
                loop = self.voices.pop(k)
                vocal = k in self.gains
                gain = self.level(k)
                self.gains.pop(k, None)
                self.entering.pop(k, None)
                self.fading.append([k, loop, self.clock, left, left, gain, vocal])
            ramp = bool(self.voices) and self.heard is not None
        states = path(self.heard, goal) if ramp else [goal]
        if len(states) > 1:
            print(f"handover in {len(states)} steps", flush=True)
        steps = [(self.master.voices(*s), s) for s in states]
        self.pool.submit(self.prepare, self.generation, steps)

    def prepare(self, generation, steps):
        """Render each (voices, state) step and queue it on a bar line."""
        for i, (wanted, state) in enumerate(steps):
            with ThreadPoolExecutor(4) as pool:
                jobs = {k: pool.submit(render, *spec) for k, spec in wanted.items()}
            loops = {}
            for key, job in jobs.items():
                if job.exception():
                    print(f"cannot play {key}: {job.exception()!r}", flush=True)
                else:
                    loops[key] = job.result()
            while self.pending and generation == self.generation:
                time.sleep(0.05)  # previous step still waiting
            with self.lock:
                if generation != self.generation or not loops:
                    return
                if not self.voices:
                    self.clock, self.tempo, self.heard = 0, state[0], state
                    self.swap(loops)
                else:
                    bar = SR * 240 / self.tempo
                    wait = STEP_BARS if i else 1
                    at = round((self.clock // bar + wait) * bar)
                    self.pending = loops, at, state[0], state

    def callback(self, out, frames, info, status):
        began = time.monotonic()
        self.underruns += bool(status.output_underflow)
        dac, period = info.outputBufferDacTime, frames / SR
        gap = self.last_dac is not None and dac - self.last_dac > 1.5 * period
        self.last_dac = dac
        self.fill(out)
        self.late += gap or time.monotonic() - began > 0.8 * period
        self.record.append(out.copy())

    def recent(self):
        """The last minute of output."""
        blocks = list(self.record)
        return np.concatenate(blocks) if blocks else np.zeros((1, 2), np.float32)

    def fill(self, out):
        with self.lock:
            done = 0
            if self.pending and self.clock + len(out) > self.pending[1]:
                done = max(0, self.pending[1] - self.clock)
                self.add(out[:done])
                loops, _, tempo, self.heard = self.pending
                at = self.clock
                # keep the beat position across tempo changes
                self.clock = round(self.clock * self.tempo / tempo)
                self.tempo = tempo
                self.swap(loops, at)
                self.pending = None
            self.add(out[done:])
        out *= 0.7  # headroom
        soft_clip(out)

    def swap(self, loops, at=0):
        """Replace the voices; at is the clock of the outgoing loops."""
        # a vocal entering over another one, even a fading one, starts at half
        singing = any(f[6] for f in self.fading)
        # outgoing renders crossfade into their replacements
        old = [
            [k, loop, at, XFADE, XFADE, self.level(k), False]
            for k, loop in self.voices.items()
            if loops.get(k) is not loop
        ]
        for fade in self.fading:
            if fade[0] in loops and fade[3] > XFADE:  # card is back: finish fast
                fade[5] *= fade[3] / fade[4]
                fade[3] = fade[4] = XFADE
        self.fading += old
        for k, loop in loops.items():
            if self.voices.get(k) is not loop:
                self.entering[k] = 0
        for k in loops.keys() & self.targets.keys() - self.gains.keys():
            self.gains[k] = 0.5 if singing else self.targets[k]
        self.voices = loops
        if self.fresh is not None and any(k[0] == self.fresh for k in loops):
            for boost in self.boosts:  # earlier boosts ramp down from here
                boost[2] = min(boost[2], boost[1] + min(boost[1], SR))
            end = round(8 * SR * 240 / self.tempo) + SR
            self.boosts.append([self.fresh, 0, end])
            self.fresh = None

    def level(self, key):
        """A voice's present gain."""
        gain = self.gains.get(key, 1.0)
        if gain == 1:
            for slot, t, end in self.boosts:
                if slot == key[0]:
                    gain *= 1 + (BOOST - 1) * max(0.0, min(t, end - t, SR) / SR)
        return gain

    def vocal_gain(self, key, frames):
        """Rise from half to full takes two bars."""
        now, target = self.gains[key], self.targets.get(key, 1.0)
        rate = 0.5 / (2 * SR * 240 / self.tempo)
        ramp = np.minimum(now + rate * np.arange(frames, dtype=np.float32), target)
        self.gains[key] = min(now + rate * frames, target)
        return ramp[:, None]

    def add(self, out):
        out.fill(0)
        frames = len(out)
        step = np.arange(frames, dtype=np.float32)
        for key, loop in self.voices.items():
            part = take(loop, self.clock, frames)
            if key in self.gains:
                part = part * self.vocal_gain(key, frames)
            if self.gains.get(key, 1) == 1:
                for slot, t, end in self.boosts:
                    if slot == key[0]:
                        shape = np.clip(np.minimum(t + step, end - t - step) / SR, 0, 1)
                        part = part * (1 + (BOOST - 1) * shape)[:, None]
            if key in self.entering:
                done = self.entering[key]
                part = part * np.minimum((done + step) / XFADE, 1)[:, None]
                self.entering[key] = done + frames
                if done + frames >= XFADE:
                    del self.entering[key]
            out += part
        for fade in self.fading:
            _, loop, at, left, length, level, _ = fade
            n = min(frames, left)
            ramp = (left - step[:n]) / length * level
            out[:n] += take(loop, at, n) * ramp[:, None]
            fade[2:4] = at + n, left - n
        self.fading = [f for f in self.fading if f[3] > 0]
        for boost in self.boosts:
            boost[1] += frames
        self.boosts = [b for b in self.boosts if b[1] < b[2]]
        self.clock += frames
