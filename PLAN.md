# Plan

## Done

- `cards.py`: card table from the APK.
- `board.py`, `mix.py`, `sound.py`: play cards from the board on macOS (Python; OpenMix is
  the reference for rules, without porting it).
- Mixing: shared clock, bar-line changes with crossfades, newest card on board 1 leads
  with gradual handover, FX loops and mix changes, vocal ducking, removal fade, new-card boost, soft clip.
- Two boards sharing one mix; a dropped board keeps its cards for 30 s.
- `--all-wild`: cards play their song's parts for the slot.
- Red lights on slots with nothing to play; the driving card blinks.
- Idle lights; log lines name the driving card and FX changes.
- Pop capture: mic recorder subprocess, shared session log, click detection.


## Open: popping (cause unconfirmed)

1. Run `board.py` in a terminal; press Enter on each pop. Collect several marks.
2. For each mark, line up `markNN-mic.wav`, `markNN-out.wav` and `events.log`.
3. Pop in both files: generated audio. Check nearby swaps, card changes, handover steps,
   boosts, soft clip and the source stems.
4. Pop in the mic file only: playback. Check late callbacks, underruns, render load and
   memory; consider rendering in a separate process.
5. Tune click detection against marked pops to reject drum hits.

Also open: hardware test of board drop and rejoin; first real-microphone run of the recorder.

## Later

- Card pickup notes.
- FX effects on other slots (delay, wah, vibe, bitcrush).
- Instrument light colours and level meters.
- Reset from the board button.
- Game modes.
