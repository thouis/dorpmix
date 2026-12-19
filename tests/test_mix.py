import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from board import Board, decode, expire, lights, number, playing, unplayable, update  # noqa: E402
from diag import clicks  # noqa: E402
from mix import Master, all_wild, parts, path  # noqa: E402
from sound import SR, XFADE, Player  # noqa: E402


def card(kind, tempo, key="", mode="", shifts=""):
    return dict(
        Type=kind,
        Tempo=str(tempo),
        Key=key,
        Mode=mode,
        KeyShifts=shifts,
        Audio=f"{kind}{tempo}",
        NumBars="32",
        WildBeatHasKey="No",
    )


class MasterRules(unittest.TestCase):
    def test_newest_card_on_board_1_leads(self):
        m = Master()
        beat, loop = card("Beat", 140), card("Loop", 100, "A", "minor")
        wild = card("Wild", 117, "Gb", "minor")

        def mix(cards):
            m.update(cards)
            return str(m).split(" (")[0]

        self.assertEqual(mix({3: beat}), "140 BPM, no key")
        self.assertEqual(mix({3: beat, 1: loop}), "100 BPM, A minor")
        self.assertEqual(mix({3: beat, 1: loop, 2: wild}), "117 BPM, Gb minor")
        self.assertEqual(mix({3: beat, 1: loop}), "100 BPM, A minor")
        self.assertEqual(mix({3: beat}), "140 BPM, A minor")  # key held

    def test_board_2_follows_even_when_board_1_empties(self):
        m = Master()
        a, b = card("Lead", 125, "Bb", "minor"), card("Lead", 95, "E", "major")
        fx = card("FX", 95, "G", "minor") | {"MusicEffect": "FxModeTempo"}
        m.update({5: b})  # alone from the start: seeds the mix
        self.assertEqual(m.state, (95, 4, "major"))
        m.update({5: b, 0: a})
        m.update({5: b, 0: a, 6: fx})
        self.assertEqual(m.state, (125, 10, "minor"))
        m.update({5: b})
        self.assertEqual(m.state, (125, 10, "minor"))
        self.assertTrue(str(m).endswith("(from held)"))
        m.update({})
        self.assertEqual(str(m), "empty")

    def test_fx_card_plays_and_changes_the_mix_once(self):
        m = Master()
        loop = card("Loop", 100, "A", "minor")
        fx = card("FX", 95, "G", "minor") | {"MusicEffect": "FxModeTempo"}
        m.update({1: loop})
        voices = m.update({1: loop, 3: fx})
        self.assertIn((3, "fx", "FX95"), voices)
        self.assertEqual(str(m).split(" (")[0], "110 BPM, A major")
        m.update({1: loop, 3: fx})
        m.update({1: loop})
        self.assertEqual(str(m).split(" (")[0], "110 BPM, A major")


class Handover(unittest.TestCase):
    def test_new_leader_ramps(self):
        p = Player(stream=False)
        p.pool.submit = lambda fn, generation, steps: sent.append(steps)
        sent = []
        a, b = card("Lead", 125, "Bb", "minor"), card("Lead", 95, "E", "major")
        p.set({0: a})
        p.voices, p.heard = {(0, "lead", "Lead125"): None}, (125, 10, "minor")
        p.set({0: a, 1: b | {"Type": "Loop"}})
        self.assertGreater(len(sent[-1]), 1)
        self.assertEqual(sent[-1][-1][1], (95, 4, "major"))
        steps = path((125, 10, "minor"), (95, 4, "major"))
        self.assertEqual(steps[-1], (95, 4, "major"))
        tempos = [125] + [s[0] for s in steps]
        keys = [10] + [s[1] for s in steps]
        self.assertTrue(all(0 < x - y <= 4 for x, y in zip(tempos, tempos[1:])))
        self.assertTrue(
            all((y - x) % 12 in (0, 0.5, 11.5) for x, y in zip(keys, keys[1:]))
        )


class Clock(unittest.TestCase):
    def test_swap_on_bar_line_crossfades(self):
        p = Player(stream=False)
        p.tempo = 120.0
        bar = SR * 2
        a, b = (1, "loop", "a"), (2, "loop", "b")
        p.voices = {a: np.full((bar, 2), 0.1, np.float32)}
        p.clock = bar - 10
        p.pending = {b: np.full((bar, 2), 0.2, np.float32)}, bar, 120.0, None
        out = np.empty((XFADE * 2, 2), np.float32)
        p.fill(out)
        np.testing.assert_allclose(out[:10], 0.07, rtol=1e-5)
        np.testing.assert_allclose(out[-10:], 0.14, rtol=1e-5)
        self.assertLess(float(np.abs(np.diff(out, axis=0)).max()), 0.001)

    def test_removal_fades_out_on_the_second_bar_line(self):
        p = Player(stream=False)
        p.tempo, bar = 120.0, SR * 2
        key = 0, "loop", "x"
        p.wanted = {key: None}
        p.voices = {key: np.ones((bar, 2), np.float32)}
        p.clock = bar // 2
        p.set({})
        out = np.empty((bar * 2, 2), np.float32)
        p.fill(out)
        end = bar * 3 // 2
        self.assertAlmostEqual(float(out[0, 0]), 0.7, 4)
        self.assertAlmostEqual(float(out[end // 2, 0]), 0.35, 4)
        self.assertEqual(float(np.abs(out[end:]).max()), 0)
        self.assertEqual(p.fading, [])

    def test_new_vocal_is_half_then_rises_over_two_bars(self):
        p = Player(stream=False)
        p.pool.submit = lambda *_: None
        sung = {"Instrument 1": "Vocal"}
        old = card("Lead", 120) | sung
        new = card("Lead", 121) | sung
        p.set({0: old})
        loop = np.full((SR * 2, 2), 0.5, np.float32)
        a, b = (0, "lead", "Lead120"), (5, "lead", "Lead121")
        p.swap({a: loop})
        p.set({0: old, 5: new})
        p.swap({a: loop, b: loop})
        self.assertEqual(p.gains, {a: 1.0, b: 0.5})
        p.boosts = []
        p.set({5: new})
        out = np.empty((SR * 2, 2), np.float32)
        p.fill(out)
        self.assertAlmostEqual(p.gains[b], 0.75, 4)
        p.fill(out)
        self.assertAlmostEqual(p.gains[b], 1.0, 4)

    def test_newest_card_boost(self):
        p = Player(stream=False)
        p.tempo, bar = 120.0, SR * 2
        p.fresh = 0
        p.swap({(0, "loop", "x"): np.full((bar, 2), 0.5, np.float32)})
        out = np.empty((bar * 10, 2), np.float32)
        p.fill(out)
        self.assertAlmostEqual(float(out[0, 0]), 0, 4)
        self.assertAlmostEqual(float(out[bar * 4, 0]), 0.35 * 10 ** (1.5 / 20), 4)
        self.assertAlmostEqual(float(out[-1, 0]), 0.35, 4)

    def test_no_steps_when_cards_change(self):
        p = Player(stream=False)
        p.pool.submit = lambda *_: None
        a, b = (0, "lead", "Lead120"), (1, "loop", "Loop100")
        loop = np.full((SR * 2, 2), 0.2, np.float32)
        one, two = card("Lead", 120), card("Loop", 100)
        heard = []

        def run(frames):
            out = np.empty((frames, 2), np.float32)
            p.fill(out)
            heard.append(out)

        p.set({0: one})
        p.swap({a: loop})
        run(SR * 3)
        p.set({0: one, 1: two})
        p.swap({a: loop.copy(), b: loop}, p.clock)  # re-render and join
        run(SR // 2)
        p.set({0: one})  # removed while boosted
        run(SR * 5)
        p.set({0: one, 1: two})  # back during its fade
        p.swap({a: p.voices[a], b: loop}, p.clock)
        run(SR)
        steps = np.abs(np.diff(np.concatenate(heard), axis=0))
        self.assertLess(float(steps.max()), 0.001)

    def test_soft_clip_holds_peaks(self):
        p = Player(stream=False)
        p.voices = {(1, "loop", "a"): np.full((SR, 2), 5.0, np.float32)}
        out = np.empty((1000, 2), np.float32)
        p.fill(out)
        self.assertLessEqual(float(out.max()), 1.0)


class Diagnostics(unittest.TestCase):
    def test_finds_a_click_in_a_tone(self):
        t = np.arange(SR) / SR
        tone = np.repeat(0.3 * np.sin(2 * np.pi * 220 * t)[:, None], 2, 1)
        self.assertEqual(clicks(tone, SR), [])
        tone[SR // 2 :] += 0.3
        self.assertAlmostEqual(clicks(tone, SR)[0], 0.5, 2)


class AllWild(unittest.TestCase):
    def test_slot_picks_parts_from_the_song(self):
        song = {"Name": "s", "Artist": "a"}
        beat = card("Beat", 100) | song
        lead = card("Lead", 100, "A", "minor") | song
        cards = all_wild({1: beat, 2: lead})
        self.assertEqual(parts(0, cards[1]), ("lead",))  # no loop in the song
        self.assertEqual(parts(1, cards[1]), ())
        m = Master()
        self.assertIn((0, "lead", "Lead100"), m.update({0: cards[1]}))
        self.assertEqual(m.key, 9)
        board = Board(0)
        board.stacks[1] = [-1]
        self.assertEqual(unplayable(board), {1})
        red = lights(board.stacks, 0, 0, {1})[0]
        self.assertEqual(red[2:4], b"\x1f\x00")


class Boards(unittest.TestCase):
    def test_driving_slot_blinks(self):
        stacks = [[1], [2], [], [], []]
        on, off = (lights(stacks, t, blink={0})[1] for t in (0.0, 1.0))
        self.assertEqual((on[:4], off[:4]), (b"\xff" * 4, b"\x22" * 4))
        self.assertEqual(on[4:8], off[4:8])

    def test_numbers_and_colours(self):
        self.assertEqual(number("DropMix M087F22", "M087F22", set()), 0)
        self.assertEqual(number("DropMix M005F44", "M087F22", set()), 1)
        self.assertEqual(number("DropMix M005F44", "typo", {1}), 0)
        self.assertEqual(lights([[1]] + [[]] * 4, 0, 1)[0][:4], b"\x1f\x60\x10\x00")

    def test_second_board_slots_and_grace(self):
        a, b = Board(0), Board(1)
        self.assertEqual(parts(5, card("Lead", 1)), ("lead",))
        update(b.stacks, [(1, 0x78B9)] + [(0, 0)] * 4, 1)
        update(b.stacks, [(None, 0)] * 5, 1)  # read errors change nothing
        self.assertEqual(b.stacks[0], [0x78B9])
        self.assertEqual(decode(bytes([0, 0, 0, 0, 0x81]) + bytes(10))[0][0], None)
        b.lost_at = 100.0
        self.assertFalse(expire([a, b], 110.0))
        self.assertTrue(expire([a, b], 131.0))
        self.assertEqual(playing([a, b]), {})


if __name__ == "__main__":
    unittest.main()
