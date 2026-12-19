"""Write content/data/cards.csv from the APK (port of OpenMix CardTables.cs).

usage: cards.py DropMix.apk
"""

import csv
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "content/data"
KEYS = "C Db D Eb E F Gb G Ab A Bb B".split()
COLS = (
    "CID,CTI,SourceCID,Name,Artist,Type,Power,Key,Mode,Tempo,Instrument 1,"
    "Instrument 2,Instrument 3,Instrument 4,Audio,Image,Icon,Ability,ScreenText,"
    "NumBars,MusicEffect,Transition,WildBeatHasKey,KeyShifts"
).split(",")


def asset(z, name):
    """Read a Unity data file, joining .splitN parts."""
    base = "assets/bin/Data/" + name
    if base in z.namelist():
        return z.read(base)
    parts = [n for n in z.namelist() if n.startswith(base + ".split")]
    return b"".join(
        z.read(n) for n in sorted(parts, key=lambda n: int(n.rsplit("split", 1)[1]))
    )


def string_at(data, pos):
    """TextAsset string: u32 length, then bytes."""
    n = struct.unpack_from("<I", data, pos)[0]
    return data[pos + 4 : pos + 4 + n]


def decode(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def fix(s):
    """Undo repeated UTF-8-read-as-cp1252 damage."""
    for _ in range(3):
        if not set(s) & set("ÃÂâ"):
            break
        raw = bytearray()
        for ch in s:
            if ord(ch) < 256:
                raw.append(ord(ch))
            else:
                raw += ch.encode("cp1252" if ch.encode("cp1252", "ignore") else "utf-8")
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            break
    return s


def read(text):
    lines = [x for x in text.replace("\r", "\n").split("\n") if x]
    return [
        {k: fix(v or "") for k, v in row.items() if k is not None}
        for row in csv.DictReader(lines)
    ]


def content_table(level0):
    pos = level0.index(b"CID,Artist,Name,Audio") - 4
    rows = []
    while pos + 4 <= len(level0):
        s = string_at(level0, pos)
        printable = sum(c in (9, 10, 13) or 32 <= c < 127 for c in s)
        if not s or len(s) > 200000 or printable <= 0.95 * len(s):
            break
        rows.append(s if s.endswith((b"\r", b"\n")) else s + b"\n")
        pos = (pos + 4 + len(s) + 3) & ~3
    return read(decode(b"".join(rows)))


def set_tables(shared):
    i = shared.find(b"CID,Source CID")
    while i >= 0:
        s = string_at(shared, i - 4)
        yield read(decode(s))
        i = shared.find(b"CID,Source CID", i + len(s))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with zipfile.ZipFile(sys.argv[1]) as z:
        content = {}
        for row in content_table(asset(z, "level0")):
            content.setdefault(row["CID"], row)
        sets = list(set_tables(asset(z, "sharedassets0.assets")))
    cards = []
    for s in (row for table in sets for row in table):
        src = s.get("Source CID", "").strip()
        c = content.get(src, {})
        row = {k: c.get(k, "") for k in ("Name", "Artist", "Key", "Mode", "Tempo")}
        row |= {k: c.get(k, "") for k in ("Audio", "Image")}
        row |= {
            "CID": s.get("CID", ""),
            "CTI": s.get("CTI", ""),
            "SourceCID": src,
            "Type": c.get("Type") or s.get("TypeRef", ""),
            "Power": s.get("Power") or c.get("Test Power", ""),
            "Instrument 1": c.get("Instrument", ""),
            "Icon": s.get("Series Icon", "").strip(),
        }
        for n in (2, 3, 4):
            row[f"Instrument {n}"] = c.get(f"Instrument {n}", "")
        for out, col in (
            ("Ability", "Ability"),
            ("ScreenText", "Screen Text"),
            ("NumBars", "Num Bars"),
            ("MusicEffect", "Music Effect"),
            ("Transition", "Transition"),
            ("WildBeatHasKey", "Wild Beat Has Key"),
        ):
            row[out] = c.get(col, "").strip()
        keys = [c.get(k, "").strip() for k in KEYS]
        row["KeyShifts"] = " ".join(k or "_" for k in keys) if any(keys) else ""
        cards.append(row)
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "cards.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, COLS)
        w.writeheader()
        w.writerows(cards)

    audio = {r["Audio"] for r in cards if r["Audio"]}
    missing = sorted(
        a for a in audio if not (ROOT / "content/audio_unpacked" / a).is_dir()
    )
    cti = [r["CTI"] for r in cards]
    print(f"content rows {len(content)}, sets {len(sets)}, cards {len(cards)}")
    print(
        f"unique CTI {len(set(cti))}, cards without Audio {sum(not r['Audio'] for r in cards)}"
    )
    print(f"audio ids {len(audio)}, without folder {len(missing)}: {missing[:10]}")
    sys.exit(not cards)


if __name__ == "__main__":
    main()
