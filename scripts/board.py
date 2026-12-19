"""Play the cards placed on up to two DropMix boards.

usage: board.py [--all-wild] [NAME of board 1]
"""

import argparse
import asyncio
import csv
import math
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from bleak import BleakClient, BleakScanner
from diag import Tee, report
from mix import all_wild, effect_text, parts, source
from sound import SR, Player

ROOT = Path(__file__).resolve().parent.parent
BASE = "cfd4-2730-4bb8-b160-502596e4c2fe"
POLL = bytes.fromhex("a31f000000000000")
BOARDS = 2
FIRST = "M087F22"  # default board 1
RED = b"\x1f\x00"  # nothing to play in this slot
# per board: (occupied, idle) IMD_LED entry, [flag R][G B]
COLORS = (b"\x10\xf0", b"\x10\x4f"), (b"\x1f\x60", b"\x1f\x60")
GRACE = 30  # seconds a dropped board keeps its cards
CARDS = {}
for table in ("data/cards.csv", "soh/cards.csv"):  # soh: extra cards
    if (ROOT / "content" / table).exists():
        with (ROOT / "content" / table).open(encoding="utf-8") as f:
            CARDS |= {int(r["CTI"]): r for r in csv.DictReader(f)}
UID_FILE = ROOT / "uid_overrides.csv"  # uid,card[,note]; card is a CID or CTI


def load_overrides(path, cards):
    """{64-bit UID: CTI} from the CSV; a UID listed here beats the card's own CTI."""
    out = {}
    if not path.exists():
        return out
    ids = {r["CID"]: cti for cti, r in cards.items()}
    with path.open(encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), 2):
            try:
                card = row["card"].strip()
                cti = ids.get(card) or int(card)
                if cti not in cards:
                    raise KeyError(card)
                out[int(row["uid"].replace(" ", ""), 16)] = cti
            except (KeyError, ValueError, TypeError, AttributeError) as e:
                print(f"{path.name} line {n}: skipped ({e!r})", flush=True)
    return out


OVERRIDES = load_overrides(UID_FILE, CARDS)
READ_UIDS = 0xA4


def parse_uids(payload):
    """A4 payload: 10-byte records with the UID big-endian in bytes 2-9."""
    return [
        int.from_bytes(payload[r + 2 : r + 10]) for r in range(0, len(payload) - 9, 10)
    ]


def match_uids(stack, uids):
    """UIDs in stack order, or None when they do not belong to the stack (CTI = UID >> 48)."""
    for order in (uids, uids[::-1]):
        if len(order) == len(stack) and all(u >> 48 == c for u, c in zip(order, stack)):
            return list(order)
    return None


def decode(frame):
    """Poll reply to [(count, CTI xor)] left to right; the board numbers right to left.

    count is None on a read error.
    """
    return [
        (
            None if frame[4 - i] & 0x80 else frame[4 - i],
            int.from_bytes(frame[13 - 2 * i : 15 - 2 * i]),
        )
        for i in range(5)
    ]


def describe(slot, cti, uid=None):
    """slot: board * 5 + position."""
    where = f"board {slot // 5 + 1} slot {slot % 5}"
    c = CARDS.get(OVERRIDES.get(uid, cti))
    if not c:
        return f"{where}: unknown card {cti}"
    kind = c["Type"].lower()
    why = "song has no part for this slot" if "Sources" in c else f"{kind} not accepted"
    played = (
        "+".join(
            p if source(c, p) is c else f"{p} (from {source(c, p)['Audio']})"
            for p in parts(slot, c)
        )
        or f"none ({why})"
    )
    effect = f"; {effect_text(c)}" if kind == "fx" else ""
    return (
        f"{where}: {c['Name']} - {c['Artist']} [{c['Type']}] plays {played}; "
        f"{c['Key']} {c['Mode']} {c['Tempo']} BPM, {c['Audio']}{effect}"
    )


class Board:
    def __init__(self, index):
        self.index = index
        self.clear()
        self.task = None
        self.lost_at = 0.0

    def clear(self):
        self.stacks = [[] for _ in range(5)]
        self.uids = [[] for _ in range(5)]  # parallel to stacks; None when unread

    @property
    def live(self):
        return self.task is not None and not self.task.done()


def top_card(board, i):
    """The card playing from a slot: a listed UID beats the CTI; unlisted or unread uses the CTI."""
    s, u = board.stacks[i], board.uids[i]
    if not s:
        return None
    uid = u[-1] if len(u) == len(s) else None
    return CARDS.get(OVERRIDES.get(uid, s[-1]))


def playing(boards):
    """{board * 5 + slot: card} for top cards that play."""
    return {
        slot: c
        for b in boards
        for i in range(5)
        if (c := top_card(b, i)) and parts(slot := b.index * 5 + i, c)
    }


def number(name, first, taken):
    """Board index: 0 for the named board, else 1; the other if taken."""
    index = 0 if name.endswith(first) else 1
    return 1 - index if index in taken else index


def unplayable(board):
    """Positions whose top card has nothing to play there."""
    return {
        i
        for i, s in enumerate(board.stacks)
        if s and not ((c := top_card(board, i)) and parts(board.index * 5 + i, c))
    }


def lights(stacks, now, board=0, red=(), blink=()):
    """(IMD_LED, LED_BRT_SEQ) payloads: occupied slots lit; idle show if empty.

    Board 1 is green on cards and blue idle; board 2 is amber.
    Slots in blink (driving the mix) alternate bright and dim each second.
    """
    occupied, idle = COLORS[board]
    if any(stacks):
        side = b"".join(
            RED if i in red else occupied if s else b"\x10\x00"
            for i, s in enumerate(stacks)
        )
        # 8 steps of 0.1 s per slot
        beat = [15 if (now + k / 10) % 2 < 1 else 2 for k in range(8)]
        slow = bytes(beat[k] << 4 | beat[k + 1] for k in range(0, 8, 2))
        levels = b"".join(
            slow if i in blink else (b"\xff" if s else b"\0") * 4
            for i, s in enumerate(stacks)
        )
        return side * 2, levels
    # dim, all slots breathing together every 8 s
    steps = [
        round(2 + 2 * (1 + math.sin(2 * math.pi * (now + k / 10) / 8)))
        for k in range(8)
    ]
    levels = bytes(steps[k] << 4 | steps[k + 1] for k in range(0, 8, 2))
    return idle * 10, levels * 5


def update(stacks, slots, board=0, uids=None):
    """Track each slot's cards from count and xor changes; uids stays parallel to stacks."""
    uids = uids if uids is not None else [[] for _ in stacks]
    for i, (count, key) in enumerate(slots):
        if count is None:
            continue
        stack, slot = stacks[i], board * 5 + i
        old = 0
        for cti in stack:
            old ^= cti
        if count == len(stack) and key == old:
            continue
        if count == len(stack) + 1:
            stack.append(key ^ old)
            fit = len(uids[i]) == len(stack) - 1
            uids[i][:] = [*uids[i], None] if fit else [None] * len(stack)
            print("placed ", describe(slot, stack[-1]), flush=True)
        elif count == len(stack) - 1 and stack and key == old ^ stack[-1]:
            uid = uids[i][-1] if len(uids[i]) == len(stack) else None
            print("removed", describe(slot, stack.pop(), uid), flush=True)
            fit = len(uids[i]) == len(stack) + 1
            uids[i][:] = uids[i][:-1] if fit else [None] * len(stack)
        elif count <= 1:
            stack[:] = [key] * count
            uids[i][:] = [None] * count
            empty = f"board {board + 1} slot {i}: empty"
            print("now    ", describe(slot, key) if count else empty)
        else:
            print(f"board {board + 1} slot {i}: lost track; lift its cards", flush=True)
            stack[:] = [key] + [0] * (count - 1)  # xor stays right; top unknown
            uids[i][:] = [None] * count


def known(board, i):
    u = board.uids[i]
    return len(u) == len(board.stacks[i]) and None not in u


async def connect(board, device, refresh, driving):
    """One connection: poll cards and drive lights until the link drops."""
    name = f"board {board.index + 1}"
    replies, buf, got = asyncio.Queue(), bytearray(), []
    tries = {}  # (slot, stack) -> UID reads attempted

    def data_tx(_, d):
        # d[1]: bit 7 = more fragments, low 6 bits = length
        buf.extend(d[2 : (d[1] & 0x3F) + 2])
        replies.put_nowait(bool(d[1] & 0x80))
        if d[1] & 0x80:
            return
        if buf[:1] == b"\xa3" and len(buf) >= 16:
            update(board.stacks, decode(buf[1:]), board.index, board.uids)
            refresh()
        elif buf[:1] == bytes([READ_UIDS]):
            got.append(bytes(buf[1:]))
        buf.clear()

    async with BleakClient(device, timeout=60) as client:

        async def write(short, data):
            sent = client.write_gatt_char(short + BASE, data, response=True)
            await asyncio.wait_for(sent, 5)

        await client.start_notify("0003" + BASE, data_tx)
        await client.start_notify("0005" + BASE, lambda *_: None)
        await client.start_notify("0004" + BASE, lambda *_: None)

        async def read_uids(i):
            """Records for slot i (position left to right is board slot 4 - i), or None."""
            got.clear()
            await write("0002", bytes([READ_UIDS, 1 << (4 - i), 0, 0, 0, 0, 0, 0]))
            try:
                while await asyncio.wait_for(replies.get(), 2):
                    await write("0004", b"\x60\x00")
            except TimeoutError:
                buf.clear()
                return None
            return parse_uids(got[-1]) if got else None

        async def fetch_uids():
            for i, stack in enumerate(board.stacks):
                key = i, tuple(stack)
                if not stack or known(board, i) or tries.get(key, 0) >= 3:
                    continue
                tries[key] = tries.get(key, 0) + 1
                found = match_uids(stack, await read_uids(i) or [])
                where = f"board {board.index + 1} slot {i}"
                if not found:
                    print(
                        f"uid    {where}: read did not match; using card defaults",
                        flush=True,
                    )
                    continue
                board.uids[i][:] = found
                uid = found[-1]
                over = OVERRIDES.get(uid)
                note = (
                    f" -> {CARDS[over]['Name']} ({CARDS[over]['Audio']})"
                    if over
                    else ""
                )
                print(f"uid    {where}: 0x{uid:016x}{note}", flush=True)
                refresh()

        await write("0008", b"\x14")
        print(f"{name} connected ({device.name})", flush=True)
        refresh()
        shown, silent = None, 0
        while client.is_connected:
            await write("0002", POLL)
            try:
                while await asyncio.wait_for(replies.get(), 2):
                    await write("0004", b"\x60\x00")
                silent = 0
            except TimeoutError:
                buf.clear()
                silent += 1
                if silent == 3:
                    raise TimeoutError("no replies") from None
            await fetch_uids()
            lead = {s - board.index * 5 for s in driving() if s is not None}
            colors, levels = lights(
                board.stacks, time.monotonic(), board.index, unplayable(board), lead
            )
            if colors != shown:  # rewriting it flashes past the brightness
                await write("0006", colors)
                shown = colors
            await write("0007", levels)
            await asyncio.sleep(0.5)


async def session(board, device, refresh, driving):
    try:
        await connect(board, device, refresh, driving)
    except Exception as e:
        print(f"board {board.index + 1}: {e!r}", flush=True)
    board.lost_at = time.monotonic()
    print(f"board {board.index + 1} disconnected", flush=True)


def expire(boards, now):
    """Clear boards gone longer than GRACE; True if any cards left."""
    gone = [
        b for b in boards if not b.live and any(b.stacks) and now - b.lost_at > GRACE
    ]
    for b in gone:
        print(f"board {b.index + 1} gone; dropping its cards", flush=True)
        b.clear()
    return bool(gone)


class Marker:
    """On a mark, save mic and generated audio into one session folder."""

    def __init__(self, folder, player):
        self.folder, self.player, self.count, self.last = folder, player, 0, 0.0
        script = Path(__file__).with_name("recorder.py")
        self.mic = subprocess.Popen(
            [sys.executable, script, folder], stdin=subprocess.PIPE, text=True
        )

    def mark(self, reason):
        self.count += 1
        self.last = time.monotonic()
        name = f"mark{self.count:02}"
        print(f"{name} ({reason})", flush=True)
        if self.mic.poll() is None:
            self.mic.stdin.write(name + "\n")
            self.mic.stdin.flush()
        else:
            print("mic recorder is not running", flush=True)
        asyncio.get_running_loop().call_later(1, self.save, name)

    def save(self, name):
        args = self.folder, "output", f"{name}-out.wav", self.player.recent(), SR
        threading.Thread(target=report, args=args).start()


def keys(loop, mark):
    """Each Enter marks a pop."""
    for _ in sys.stdin:
        loop.call_soon_threadsafe(mark, "key")


async def main(first, wild):
    if not CARDS:
        raise SystemExit("no cards in content/; see data_organization.md")
    if wild:
        CARDS.update(all_wild(CARDS))
    folder = ROOT / "content/logs" / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    sys.stdout = Tee(folder, "play")
    player = Player()
    marker = Marker(folder, player)
    boards = {}  # address -> Board

    def refresh():
        player.set(playing(boards.values()))

    def driving():
        """Slots setting tempo and key."""
        return player.master.tempo_slot, player.master.key_slot

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGUSR1, marker.mark, "signal")
    if sys.stdin.isatty():
        threading.Thread(target=keys, args=(loop, marker.mark), daemon=True).start()
    print(f"press Enter when you hear a pop; logging to {folder}", flush=True)
    print("scanning; press a board button (Ctrl-C stops)", flush=True)
    faults = 0, 0
    while True:
        if sum(b.live for b in boards.values()) < BOARDS:
            found = await BleakScanner.discover(timeout=3, return_adv=True)
            for address, (device, adv) in found.items():
                name = adv.local_name or device.name or ""
                if "dropmix" not in name.lower():
                    continue
                board = boards.get(address)
                if board is None:
                    if len(boards) == BOARDS:
                        continue
                    taken = {b.index for b in boards.values()}
                    board = boards[address] = Board(number(name, first, taken))
                if not board.live and sum(b.live for b in boards.values()) < BOARDS:
                    board.task = asyncio.create_task(
                        session(board, device, refresh, driving)
                    )
        else:
            await asyncio.sleep(1)
        if expire(boards.values(), time.monotonic()):
            refresh()
        if (player.underruns, player.late) != faults:
            faults = player.underruns, player.late
            print("audio underruns: %d, late callbacks: %d" % faults, flush=True)
            if time.monotonic() - marker.last > 30:
                marker.mark("audio fault")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description="Play cards on DropMix boards.")
    args.add_argument("first", nargs="?", default=FIRST, help="name of board 1")
    args.add_argument(
        "--all-wild", action="store_true", help="cards play their song's slot parts"
    )
    opts = args.parse_args()
    try:
        asyncio.run(main(opts.first, opts.all_wild))
    except KeyboardInterrupt:
        pass
