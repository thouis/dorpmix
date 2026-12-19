import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import board  # noqa: E402
from board import (
    Board,
    load_overrides,
    match_uids,
    parse_uids,
    playing,
    top_card,
    unplayable,
    update,
)  # noqa: E402

LOOP = dict(
    Type="Loop",
    Name="Loop",
    Audio="L",
    Key="C",
    Mode="minor",
    Tempo="100",
    NumBars="16",
    CID="orig",
    Artist="a",
    MusicEffect="",
)
SOH = dict(
    Type="Loop",
    Name="SoH",
    Audio="S",
    Key="F",
    Mode="minor",
    Tempo="92",
    NumBars="16",
    CID="soh_x",
    Artist="a",
    MusicEffect="",
)
BEAT = dict(
    Type="Beat",
    Name="Beat",
    Audio="B",
    Key="",
    Mode="",
    Tempo="120",
    NumBars="16",
    CID="beat",
    Artist="a",
    MusicEffect="",
)
CARDS = {7: LOOP, 900001: SOH, 8: BEAT}


def uid(cti, serial):
    return cti << 48 | serial


def record(u):
    return b"\x00\x01" + u.to_bytes(8, "big")


class Reading(unittest.TestCase):
    def test_parse(self):
        u1, u2 = uid(7, 5), uid(8, 6)
        self.assertEqual(parse_uids(record(u1) + record(u2)), [u1, u2])
        self.assertEqual(parse_uids(b""), [])
        self.assertEqual(parse_uids(record(u1)[:9]), [])  # truncated record

    def test_match(self):
        a, b = uid(7, 1), uid(8, 2)
        self.assertEqual(match_uids([7, 8], [a, b]), [a, b])
        self.assertEqual(match_uids([7, 8], [b, a]), [a, b])  # either order
        self.assertIsNone(match_uids([7, 7], [a, b]))
        self.assertIsNone(match_uids([7], [a, b]))  # wrong count
        self.assertIsNone(match_uids([9], [a]))  # another slot's card


class Overrides(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "u.csv")
            path.write_text(text)
            return load_overrides(path, CARDS)

    def test_rows(self):
        got = self.load(
            "uid,card,note\n0x0007000000000005,soh_x,a\n 0007 0000 0000 0006 ,8,b\nzz,soh_x,\n0007000000000007,nope,\n"
        )
        self.assertEqual(got, {uid(7, 5): 900001, uid(7, 6): 8})

    def test_missing_file(self):
        self.assertEqual(load_overrides(Path("/nonexistent.csv"), CARDS), {})


class Playing(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(board, "CARDS", CARDS),
            mock.patch.object(board, "OVERRIDES", {uid(7, 5): 900001}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def board(self, uids):
        b = Board(0)
        b.stacks[1] = [7]
        b.uids[1] = uids
        return b

    def test_uid_beats_cti(self):
        self.assertIs(top_card(self.board([uid(7, 5)]), 1), SOH)

    def test_unlisted_uid_gives_default(self):
        self.assertIs(top_card(self.board([uid(7, 6)]), 1), LOOP)

    def test_unread_gives_default(self):
        self.assertIs(top_card(self.board([None]), 1), LOOP)
        self.assertIs(top_card(self.board([]), 1), LOOP)
        self.assertIsNone(top_card(Board(0), 0))

    def test_playing_uses_override(self):
        self.assertEqual(playing([self.board([uid(7, 5)])]), {1: SOH})
        self.assertEqual(playing([self.board([uid(7, 6)])]), {1: LOOP})

    def test_unplayable_follows_override(self):
        b = self.board([uid(7, 5)])
        b.stacks[0], b.uids[0] = [8], [uid(8, 1)]  # beat in slot 0 plays nothing
        self.assertEqual(unplayable(b), {0})
        b.uids[0] = [uid(7, 5)]  # same slot, listed UID: loop plays there
        self.assertEqual(unplayable(b), set())


class Tracking(unittest.TestCase):
    def test_uids_stay_parallel(self):
        stacks, uids = [[] for _ in range(5)], [[] for _ in range(5)]
        with mock.patch.object(board, "CARDS", CARDS):
            update(stacks, [(1, 7)] + [(0, 0)] * 4, 0, uids)
            self.assertEqual(uids[0], [None])
            uids[0][0] = uid(7, 5)
            update(stacks, [(2, 7 ^ 8)] + [(0, 0)] * 4, 0, uids)
            self.assertEqual((stacks[0], uids[0]), ([7, 8], [uid(7, 5), None]))
            update(stacks, [(1, 7)] + [(0, 0)] * 4, 0, uids)
            self.assertEqual((stacks[0], uids[0]), ([7], [uid(7, 5)]))
            update(stacks, [(0, 0)] * 5, 0, uids)
            self.assertEqual((stacks[0], uids[0]), ([], []))

    def test_old_call_still_works(self):
        stacks = [[] for _ in range(5)]
        with mock.patch.object(board, "CARDS", CARDS):
            update(stacks, [(1, 7)] + [(0, 0)] * 4, 0)
        self.assertEqual(stacks[0], [7])

    def test_known(self):
        b = Board(0)
        b.stacks[0], b.uids[0] = [7], [None]
        self.assertFalse(board.known(b, 0))
        b.uids[0] = [uid(7, 1)]
        self.assertTrue(board.known(b, 0))


class StackTest(unittest.TestCase):
    def test_mismatched_removal_then_recovery(self):
        stacks = [[7, 8, 9]] + [[] for _ in range(4)]
        for slot in ((2, 1), (1, 1), (0, 0)):
            update(stacks, [slot] + [(0, 0)] * 4)
            self.assertEqual(len(stacks[0]), slot[0])


if __name__ == "__main__":
    unittest.main()
