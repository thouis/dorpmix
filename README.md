# dorpmix

Play DropMix cards from a physical board on macOS, or two boards at once in a shared mix. Mixing rules follow
[OpenMix](https://github.com/unisasquatch/OpenMix) by unisasquatch; `scripts/cards.py` is a port of its
`CardTables.cs`.

No game data is included. You supply your own DropMix 1.9.0 APK and decrypted audio in
`content/` (see [data_organization.md](data_organization.md)).

## Setup

```sh
brew install ffmpeg rubberband
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run

```sh
.venv/bin/python scripts/cards.py path/to/DropMix.apk   # card table
.venv/bin/python -u scripts/board.py                    # press board buttons; Ctrl-C stops
```

Options: `board.py [--all-wild] [board 1 name]`. With `--all-wild`, a non-FX card plays
whichever parts of its song the slot takes, borrowing from the song's other cards.

## Special-casing cards by UID

`board.py` reads each placed card's 64-bit UID (board command A4) and prints it
(`uid    board 1 slot 2: 0x...`). List UIDs in `uid_overrides.csv` (`uid,card,note`; `card` is a
CID, or a CTI). A listed UID plays that card; an unlisted or
unread UID plays the card its CTI names. The CTI is the top 16 bits of the UID.

## Pops

Press Enter when you hear one (or `kill -USR1 <pid>`); audio faults mark themselves.
Each run writes `content/logs/<time>/`: `events.log` from both processes, and for each mark
the last 30 s from the mic (`markNN-mic.wav`) and 60 s of generated audio (`markNN-out.wav`).
The log lists detected clicks; drum hits may count. macOS asks for microphone access.

## Behaviour

- Up to two boards share one mix and may join at any time.
- A dropped board keeps its cards for 30 s.
- The top card of each slot plays, if the slot accepts its type. Left to right: lead/loop,
  loop, loop/beat, beat, beat/bass. Wilds play the slot's parts; FX cards go anywhere.
- Board 1 (`M087F22`, or the name given) leads: its newest card sets tempo, its newest keyed card key
  and mode. FX cards lead only when no other card can.
- Board 2 follows, and the mix holds if board 1 empties. Board 2 sets only what was never
  set, and its FX cards leave tempo and key alone.
- When tempo or key changes, tempo ramps and key slides by quarter tones, a step per bar.
- Changes land on bar lines; removed cards fade out.
- A vocal added over another plays at half volume, rising over two bars once it is oldest.
- FX cards play their loop; on board 1 they change key, mode or tempo until it empties.
- The newest card is boosted 1.5 dB for eight bars; output is soft clipped.
- Board 1 glows blue when empty and lights cards green; board 2 uses amber for both.
  A slot whose card has nothing to play there lights red. Cards setting tempo or key
  blink slowly.

## Tests

```sh
.venv/bin/python -m unittest discover tests
```
