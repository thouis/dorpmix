# Data layout

None of this is tracked in git.

## `content/`

```
audio_unpacked/<AudioId>/<AudioId>/{midi,patches,samples/*.ogg,*.midisong}
audio_unpacked/_obb/              from OBB assets/fusion/
obb_other/                        remaining OBB audio
cardassets/card_png/<Image>.png   optional card art
data/cards.csv                    written by scripts/cards.py
report.json                       conversion counts and failures
logs/<time>/                      events.log, markNN-{mic,out}.wav
```

## Playback chain

`cards.csv` row (`CTI` from the board) -> `Audio` folder -> `<name>_<part>_<maj|min>.midisong`
-> MIDI + `.fusion` patch -> `.ogg` samples.
