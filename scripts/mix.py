"""Mix master rules: the newest card on board 1 sets tempo, key and mode."""

import math

KEYS = "C Db D Eb E F Gb G Ab A Bb B".split()
TEMPO_LIMITS = 60, 180  # assumed
TEMPO_STEP = 4  # largest BPM change per handover step
# FX card music effect: (toggle mode, semitones up, BPM change); from the APK's level0
EFFECTS = {
    "FxBitCrush": (True, 0, 0),
    "FxMode": (True, 0, 0),
    "FxModeKey1": (True, 1, 0),
    "FxModeTempo": (True, 0, 10),
    "FxModeTempoSlow": (True, 0, -10),
    **{f"Fx{n}Key{k}": (False, k, 0) for n in ("Delay", "Vibe", "Wah") for k in (1, 2)},
    **{f"Fx{n}Tempo": (False, 0, 5) for n in ("Delay", "Gain", "Vibe", "Wah")},
    "FxGainKey1": (False, 1, 0),
}
# per slot, left to right; slot numbers run on across boards (board * 5 + slot)
ACCEPTS = (("lead", "loop"), ("loop",), ("loop", "beat"), ("beat",), ("beat", "bass"))


def path(start, goal):
    """(tempo, key, mode) steps: tempo ramps, key slides by quarter tones."""
    tempo, key, mode = start
    new_tempo, new_key, new_mode = goal
    walk = 0
    if key is not None and new_key is not None:
        walk = (new_key - key) % 12
        walk -= 12 if walk > 6 else 0
    n = max(math.ceil(abs(walk) * 2), math.ceil(abs(new_tempo - tempo) / TEMPO_STEP), 1)
    steps = []
    for i in range(1, n):
        if key is None or new_key is None:
            at = new_key
        else:
            at = round(2 * (key + walk * i / n)) / 2 % 12
        steps.append(
            (
                round(tempo + (new_tempo - tempo) * i / n, 1),
                at,
                mode if mode and i <= n / 2 else new_mode,
            )
        )
    return [*steps, goal]


def shift_for(card, key):
    """Transposition for a mix key that may lie between semitones."""
    low = int(key // 1)
    frac = key - low
    a = transpose(card, low % 12)
    if not frac:
        return a
    b = transpose(card, (low + 1) % 12)
    return a + (b - a if abs(b - a) <= 1 else 1) * frac  # skip octave wraps


def effect_text(card):
    """What an FX card does to the mix."""
    toggle, up, bpm = EFFECTS.get(card["MusicEffect"], (False, 0, 0))
    changes = ["flips major/minor"] if toggle else []
    changes += [f"key +{up} semitone{'s' if up > 1 else ''}"] if up else []
    changes += [f"tempo {bpm:+d} BPM"] if bpm else []
    return ", ".join(changes) or "no mix change"


def all_wild(cards):
    """{id: card} where each non-FX card has every part its song has on any card.

    "Sources" maps part -> the card supplying it: itself, a single-part card, a wild.
    """
    songs = {}
    for c in cards.values():
        if c["Type"] != "FX":
            songs.setdefault((c["Name"], c["Artist"]), []).append(c)
    out = dict(cards)
    for key, c in cards.items():
        if c["Type"] == "FX":
            continue
        sources = {}
        for s in sorted(
            songs[c["Name"], c["Artist"]],
            key=lambda s: (s is not c, s["Type"] == "Wild"),
        ):
            kind = s["Type"].lower()
            for p in ("lead", "loop", "beat", "bass") if kind == "wild" else (kind,):
                sources.setdefault(p, s)
        out[key] = c | {"Sources": sources}
    return out


def source(card, part):
    """The card whose audio plays this part."""
    return card.get("Sources", {}).get(part, card)


def parts(slot, card):
    if "Sources" in card:
        return tuple(p for p in ACCEPTS[slot % 5] if p in card["Sources"])
    kind = card["Type"].lower()
    if kind == "fx":
        return ("fx",)  # own loop, any slot
    if kind == "wild":
        return ACCEPTS[slot % 5]
    return (kind,) if kind in ACCEPTS[slot % 5] else ()


def keyed(card, part):
    wild_beat = card["Type"] == "Wild" and part == "beat"
    return card["Key"] in KEYS and not (wild_beat and card["WildBeatHasKey"] != "Yes")


def transpose(card, key):
    """Semitones into the mix key: the card's table, else nearest (tritone up)."""
    table = card["KeyShifts"].split()
    if len(table) == 12 and table[key] != "_":
        return int(table[key])
    d = (key - KEYS.index(card["Key"])) % 12
    return d - 12 if d > 6 else d


class Master:
    def __init__(self):
        self.cards = {}  # slot -> card, oldest first
        self.tempo = self.key = self.mode = None
        self.tempo_slot = self.key_slot = None  # None while held
        self.toggled, self.up, self.bpm = False, 0, 0  # accumulated FX changes

    def update(self, cards):
        """cards: {slot: card} that play. Returns voices at the new state."""
        new = [s for s, c in sorted(cards.items()) if self.cards.get(s) != c]
        self.cards = {s: c for s, c in self.cards.items() if cards.get(s) == c}
        if all(s >= 5 for s in self.cards):
            self.toggled, self.up, self.bpm = False, 0, 0
        for slot in new:
            self.cards[slot] = cards[slot]
            if slot < 5 and cards[slot]["Type"] == "FX":
                self.apply(cards[slot]["MusicEffect"])
        self.lead()
        return self.voices(*self.state)

    @property
    def state(self):
        return self.tempo, self.key, self.mode

    def voices(self, tempo, key, mode):
        """{(slot, part, audio): (audio, part, mode, tempo, semis, formant, bars)}"""
        voices = {}
        for slot, c in self.cards.items():
            for p in parts(slot, c):
                s = source(c, p)
                shift = key is not None and keyed(s, p)
                voices[slot, p, s["Audio"]] = (
                    s["Audio"],
                    p,
                    mode or s["Mode"],
                    tempo,
                    shift_for(s, key) if shift else 0,
                    slot % 5 == 0,
                    int(s["NumBars"] or 0),
                )
        return voices

    def vocals(self):
        """Voice keys of sung leads, oldest first."""
        return [
            (slot, "lead", s["Audio"])
            for slot, c in self.cards.items()
            if "lead" in parts(slot, c)
            and (s := source(c, "lead"))
            and "Vocal" in [s.get(f"Instrument {i}") for i in range(1, 5)]
        ]

    def apply(self, effect):
        """One-off change on placement; lasts until board 1 empties."""
        toggle, up, bpm = EFFECTS.get(effect, (False, 0, 0))
        self.toggled ^= toggle
        self.up += up
        self.bpm += bpm

    def lead(self):
        """From the newest card on board 1, FX last; otherwise held.

        Board 2 only supplies a tempo or key that was never set.
        """
        self.tempo_slot = self.key_slot = None
        newest = sorted(
            (s for s in reversed(self.cards) if s < 5),
            key=lambda s: self.cards[s]["Type"] == "FX",
        )
        spare = [s for s in self.cards if s >= 5]
        low, high = TEMPO_LIMITS
        for slot in newest or (spare if self.tempo is None else []):
            tempo = float(self.cards[slot]["Tempo"]) + self.bpm
            self.tempo, self.tempo_slot = min(max(tempo, low), high), slot
            break
        for slot in newest + (spare if self.key is None else []):
            card = self.cards[slot]
            found = [
                source(card, p) for p in parts(slot, card) if keyed(source(card, p), p)
            ]
            if found:
                c = found[0]
                self.key = (KEYS.index(c["Key"]) + self.up) % 12
                self.mode = c["Mode"] or None
                if self.toggled:
                    flip = {"major": "minor", "minor": "major"}
                    self.mode = flip.get(self.mode, self.mode)
                self.key_slot = slot
                break

    def __str__(self):
        if not self.cards:
            return "empty"
        key = "no key" if self.key is None else f"{KEYS[self.key]} {self.mode}"
        text = f"{self.tempo:g} BPM, {key}"
        tempo, tone = (
            "held" if s is None else self.name(s)
            for s in (self.tempo_slot, self.key_slot)
        )
        if self.key is None or self.tempo_slot == self.key_slot:
            return f"{text} (from {tempo})"
        return f"{text} (tempo {tempo}; key {tone})"

    def name(self, slot):
        title = self.cards[slot].get("Name", self.cards[slot]["Audio"])
        return f"{title}, board {slot // 5 + 1} slot {slot % 5}"
