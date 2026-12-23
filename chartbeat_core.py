"""
Chartbeat core: drum MIDI -> Clone Hero Pro Drums song folder.

No GUI imports here, so it can be tested headlessly and used from the command line:

    python chartbeat_core.py song.mid --out "Songs/Artist - Title" \
        --name "Title" --artist "Artist" --charter "Nagy" --ride green --starts-at 20.571

Rules this encodes (each one cost real debugging time):
  * .chart cymbal flags 66/67/68 mark yellow/blue/green as CYMBALS.
    This is the OPPOSITE of .mid, where 110/111/112 mark them as toms.
  * Every [Block] must have ASCENDING tick values. One line out of order and
    Clone Hero silently drops the song from the library with no error.
  * Never write the song.ini `delay` tag (deprecated, breaks stem alignment).
    Intros are handled by shifting the chart by whole bars instead. The silent bars get
    their own tempo, so the first drum lands exactly when it does in the audio.
  * Never write `song_length`; the game reads it from the audio.
  * `TS 6` means 6/4. The lower number goes in as a power of two: 6/8 is `TS 6 3`.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

KICK, RED, YEL, BLU, GRN = 0, 1, 2, 3, 4
CYM_FLAG = {YEL: 66, BLU: 67, GRN: 68}

# General MIDI drum map -> (lane, is_cymbal)
GM = {
    35: (KICK, False), 36: (KICK, False),
    37: (RED, False), 38: (RED, False), 40: (RED, False),
    42: (YEL, True), 44: (YEL, True), 46: (YEL, True),      # hi-hat
    48: (YEL, False), 50: (YEL, False),                      # high toms
    45: (BLU, False), 47: (BLU, False),                      # mid toms
    41: (GRN, False), 43: (GRN, False),                      # floor toms
}
CRASHES, RIDES = (49, 52, 55, 57), (51, 53, 59)
AUDIO_EXTENSIONS = {".ogg", ".mp3", ".wav", ".flac", ".m4a", ".opus"}


# --------------------------------------------------------------------------
# MIDI reading and lane mapping
# --------------------------------------------------------------------------

def build_map(ride_lane: str) -> dict:
    """'green' puts ride on green and crash on blue; 'blue' is the reverse."""
    m = dict(GM)
    ride, crash = (GRN, BLU) if ride_lane == "green" else (BLU, GRN)
    for n in RIDES:
        m[n] = (ride, True)
    for n in CRASHES:
        m[n] = (crash, True)
    return m


def read_midi(path):
    import mido
    mf = mido.MidiFile(str(path))
    res = mf.ticks_per_beat
    events, tempos, sigs = defaultdict(set), [], {}
    for track in mf.tracks:
        t = 0
        for msg in track:
            t += msg.time
            if msg.type == "set_tempo":
                tempos.append((t, 60_000_000 / msg.tempo))
            elif msg.type == "time_signature":
                sigs[t] = (msg.numerator, msg.denominator)
            elif msg.type == "note_on" and msg.velocity > 0:
                events[t].add(msg.note)
    if not any(t == 0 for t, _ in tempos):
        tempos.append((0, 120.0))           # the MIDI default until the first marker
    sigs.setdefault(0, (4, 4))
    return res, events, sorted(dict(sorted(set(tempos))).items()), [(t, *sigs[t]) for t in sorted(sigs)]


@dataclass(frozen=True)
class Bar:
    start: int
    length: int
    beats: int          # 6/8 is 6 beats...
    unit: int           # ...of an eighth
    pulse: int          # ticks from one felt beat to the next: a dotted quarter in 6/8, a quarter in 4/4


def bar_list(sigs, res, last) -> list[Bar]:
    """Every bar up to the one after tick `last`, following changes of time signature."""
    bars, t, i = [], 0, 0
    while not bars or bars[-1].start <= last:
        while i + 1 < len(sigs) and sigs[i + 1][0] <= t:
            i += 1
        _, beats, unit = sigs[i]
        length = max(1, res * 4 * beats // unit)
        if i + 1 < len(sigs):               # a change in the middle of a bar starts a new one
            length = min(length, sigs[i + 1][0] - t)
        bars.append(Bar(t, length, beats, unit, res * 3 // 2 if unit == 8 and beats in (6, 9, 12) else res))
        t += length
    return bars


def seconds_at(tick, tempos, res) -> float:
    """When a tick is heard, counted from the start of the MIDI."""
    total = 0.0
    for (start, bpm), (end, _) in zip(tempos, tempos[1:] + [(tick, 0)]):
        if start < tick:
            total += (min(end, tick) - start) * 60 / (bpm * res)
    return total


def bar_at(bars, tick) -> int:
    """Index of the bar that holds a tick."""
    return bisect_right(bars, tick, key=lambda b: b.start) - 1


def to_lanes(events, notemap):
    out = defaultdict(dict)
    unmapped = set()
    for t, notes in events.items():
        for n in notes:
            if n not in notemap:
                unmapped.add(n)
                continue
            lane, cym = notemap[n]
            flag = CYM_FLAG[lane] if (cym and lane in CYM_FLAG) else None
            # a tom never overwrites a cymbal already placed on this lane/tick
            if lane not in out[t] or out[t][lane] is None:
                out[t][lane] = flag
    return out, sorted(unmapped)


# --------------------------------------------------------------------------
# Difficulty reduction, fills, star power
# --------------------------------------------------------------------------

def thin(ticks, gap):
    kept, last = [], None
    for t in sorted(ticks):
        if last is None or t - last >= gap:
            kept.append(t)
            last = t
    return set(kept)


def reduce_chart(src, bars, grid, hat_grid, gap):
    """Keep what falls on a coarser grid, counted from the start of each bar. `grid` and
    `hat_grid` take a bar and return ticks; kicks and snares also stay `gap` ticks apart."""
    by_lane = defaultdict(dict)
    for t, lanes in src.items():
        bar = bars[bar_at(bars, t)]
        for lane, flag in lanes.items():
            if (t - bar.start) % (hat_grid if lane == YEL else grid)(bar) == 0:
                by_lane[lane][t] = flag
    out = defaultdict(dict)
    for lane, hits in by_lane.items():
        for t in thin(hits, gap) if lane in (KICK, RED) else hits:
            out[t][lane] = hits[t]
    for lanes in out.values():              # no hi-hat stacked on a snare
        if RED in lanes and YEL in lanes:
            del lanes[YEL]
    return out


def place_fills(notes, res, bars, every=4):
    """One fill per `every` bars, half a bar long, only where the next bar has a
    note near beat one (otherwise there's nothing to activate on)."""
    hits = sorted(notes)

    def played(start, end):
        i = bisect_left(hits, start)
        return i < len(hits) and hits[i] < end

    return [(b.start + b.length // 2, b.length // 2)
            for n, (b, after) in enumerate(zip(bars, bars[1:]), start=1)
            if n % every == 0 and played(b.start, after.start) and played(after.start, after.start + res // 2)]


def place_sp(fills, bars, span=4):
    """A star power phrase before every other fill, `span` bars long."""
    sp = []
    for i, (ftick, _) in enumerate(fills):
        b = bar_at(bars, ftick)
        if i % 2 or b < span:
            continue
        start = bars[b - span].start + min(ftick - bars[b].start, bars[b - span].length - 1)
        if any(s <= start < s + l for s, l in sp):
            continue
        sp.append((start, ftick - start))
    return sp


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

def render_chart(meta, res, tempos, sigs, diffs, fills, sp, shift, intro_bpm=None) -> str:
    def block(name, rows):
        body = "\n".join(f"  {t} = {e}" for t in sorted(rows) for e in sorted(rows[t]))
        return f"[{name}]\n{{\n{body}\n}}"

    out = ["[Song]\n{"]
    for k, v in meta.items():
        out.append(f'  {k} = "{v}"' if isinstance(v, str) else f"  {k} = {v}")
    out.append(f"  Resolution = {res}\n}}")

    sync = defaultdict(list)
    for t, beats, unit in sigs:
        sync[t + shift if t else 0].append(f"TS {beats}" + (f" {unit.bit_length() - 1}" if unit != 4 else ""))
    if intro_bpm:
        sync[0].append(f"B {round(intro_bpm * 1000)}")
    for t, b in tempos:
        sync[t + shift if t or intro_bpm else 0].append(f"B {round(b * 1000)}")
    out.append(block("SyncTrack", sync))
    out.append("[Events]\n{\n}")

    for name, data in diffs:
        rows = defaultdict(list)
        for t, lanes in data.items():
            for lane, flag in sorted(lanes.items()):
                rows[t + shift].append(f"N {lane} 0")
                if flag:
                    rows[t + shift].append(f"N {flag} 0")
        for t, l in fills:
            rows[t + shift].append(f"S 64 {l}")
        for t, l in sp:
            rows[t + shift].append(f"S 2 {l}")
        out.append(block(name, rows))

    return "\n".join(out) + "\n"


def validate(text) -> tuple[bool, list[str]]:
    """Ascending ticks and well-formed lines in every block. Run before shipping."""
    ok, lines_out = True, []
    for name, body in re.findall(r'\[(.+?)\]\s*\{(.*?)\n\}', text, re.S):
        if name == "Song" or not body.strip():
            continue
        lines = body.strip().split("\n")
        if name == "SyncTrack":
            pattern = r'\s*\d+ = (TS \d+( \d+)?|B \d+|A \d+)\s*$'
        else:
            pattern = r'\s*\d+ = (N \d+ \d+|S \d+ \d+|E ".*")\s*$'
        bad = [l for l in lines if not re.match(pattern, l)]
        ticks = [int(re.match(r'\s*(\d+)', l).group(1)) for l in lines if re.match(r'\s*\d+', l)]
        asc = ticks == sorted(ticks)
        ok &= asc and not bad
        lines_out.append(f"{name:14s} {len(lines):5d} lines  ascending={asc}  malformed={len(bad)}")
    return ok, lines_out


def render_song_ini(name, artist, album="", genre="", year="", charter="") -> str:
    # No `delay` and no `song_length` on purpose - see module docstring.
    return "\n".join([
        "[Song]",
        f"name = {name}",
        f"artist = {artist}",
        f"album = {album}",
        f"genre = {genre}",
        f"year = {year}",
        f"charter = {charter}",
        "pro_drums = True",
        "five_lane_drums = False",
        "diff_drums = 3",
        "diff_drums_real = 3",
        "diff_guitar = -1",
        "diff_bass = -1",
        "diff_rhythm = -1",
        "diff_keys = -1",
        "diff_vocals = -1",
        "preview_start_time = 0",
        "video_start_time = 0",
        "",
    ])


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

@dataclass
class SongInfo:
    name: str = "Unknown"
    artist: str = "Unknown"
    album: str = ""
    genre: str = "rock"
    year: str = ""
    charter: str = ""


@dataclass
class ChartResult:
    text: str
    ok: bool
    report: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def midi_summary(midi_path) -> dict:
    """Quick facts used by the GUI to help pick the intro shift."""
    res, events, tempos, sigs = read_midi(midi_path)
    drums = to_lanes(events, build_map("green"))[0]
    bpm, (_, beats, unit) = tempos[0][1], sigs[0]
    quarters = beats * 4 / unit             # tempo counts quarter notes, whatever the signature
    return {"bpm": bpm, "beats_per_bar": quarters, "signature": (beats, unit), "resolution": res,
            "bar_seconds": quarters * 60 / bpm, "tempo_changes": len(tempos),
            "first_drum": seconds_at(min(drums, default=0), tempos, res)}


def bars_for_intro(seconds: float, bpm: float, beats_per_bar: float = 4) -> int:
    """How many whole bars fit before the drums enter."""
    return max(0, round(seconds / (beats_per_bar * 60 / bpm)))


def intro_bars(starts_at: float, summary: dict) -> int:
    """Bars to add so the first drum can land `starts_at` seconds into the audio."""
    silence = starts_at - summary["first_drum"]
    bars = bars_for_intro(silence, summary["bpm"], summary["beats_per_bar"])
    return bars or int(silence > .02)       # even a short silence needs one bar to live in


def make_chart(midi_path, info: SongInfo, ride="green", shift_bars=0, fill_every=4, starts_at=None) -> ChartResult:
    res, events, tempos, sigs = read_midi(midi_path)
    expert, unmapped = to_lanes(events, build_map(ride))
    warnings = []
    if unmapped:
        warnings.append(f"Unmapped MIDI notes ignored: {unmapped}")
    if not expert:
        warnings.append("No drum notes found - is this a drum MIDI (General MIDI channel 10)?")

    bars = bar_list(sigs, res, max(expert, default=0))
    diffs = [
        ("ExpertDrums", expert),
        ("HardDrums",   reduce_chart(expert, bars, lambda b: res // 4, lambda b: res // 2, res // 2)),
        ("MediumDrums", reduce_chart(expert, bars, lambda b: res // 2, lambda b: b.pulse, bars[0].pulse)),
        ("EasyDrums",   reduce_chart(expert, bars, lambda b: b.pulse, lambda b: b.pulse * 2, bars[0].pulse * 2)),
    ]
    fills = place_fills(expert, res, bars, fill_every)
    sp = place_sp(fills, bars)
    shift = shift_bars * bars[0].length

    # Whole bars rarely fill the intro exactly. Nothing is played there, so its tempo can make up the difference.
    bpm, intro_bpm = tempos[0][1], None
    first = seconds_at(min(expert, default=0), tempos, res)
    lands = first + shift * 60 / (bpm * res)
    if starts_at and expert and abs(lands - starts_at) > .005:
        silence = starts_at - first
        if shift and silence > 0:
            intro_bpm, lands = shift * 60 / (silence * res), starts_at
        else:
            warnings.append(f"The first drum plays at {lands:.2f} s, not {starts_at:.2f} s: " + (
                "the MIDI already has a longer intro than that." if silence < 0 else "the intro shift is 0 bars."))

    meta = {"Name": info.name, "Artist": info.artist, "Charter": info.charter,
            "Album": info.album, "Year": info.year, "Offset": 0, "Player2": "bass",
            "Difficulty": 0, "PreviewStart": 0, "PreviewEnd": 0,
            "Genre": info.genre, "MediaType": "cd", "MusicStream": "song.ogg"}

    text = render_chart(meta, res, tempos, sigs, diffs, fills, sp, shift, intro_bpm)
    ok, report = validate(text)

    counts = {n: sum(len(v) for v in d.values()) for n, d in diffs}
    counts.update(fills=len(fills), star_power=len(sp))
    summary = [
        f"{info.name} - {info.artist}",
        f"{bpm:.2f} BPM start, {len(tempos)} tempo change(s), {sigs[0][1]}/{sigs[0][2]}, resolution {res}",
        f"Intro shift: {shift_bars} bars = {shift} ticks, first drum at {lands:.3f} s"
        + (f" (intro at {intro_bpm:.3f} BPM)" if intro_bpm else ""),
        f"{len(fills)} fills, {len(sp)} star power phrases",
    ] + [f"{n:12s} {c:5d} notes" for n, c in counts.items() if n.endswith("Drums")]
    return ChartResult(text, ok, summary + ["", "Validation:"] + report, warnings, counts)


def find_ffmpeg() -> Optional[str]:
    return shutil.which("ffmpeg")


def install_audio(src: Path, dest_dir: Path, stem: str = "song") -> str:
    """Copy an .ogg as-is, or convert other formats to .ogg with ffmpeg."""
    src = Path(src)
    dest = dest_dir / f"{stem}.ogg"
    if src.suffix.lower() == ".ogg":
        shutil.copyfile(src, dest)
        return f"Copied {src.name} -> {dest.name}"
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(f"{src.name} is not .ogg and ffmpeg was not found to convert it. "
                           "Install ffmpeg or convert the file to .ogg first.")
    proc = subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(src),
                           "-vn", "-c:a", "libvorbis", "-q:a", "6", str(dest)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.strip()[:300]}")
    return f"Converted {src.name} -> {dest.name}"


def safe_folder_name(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "", text).strip().rstrip(".") or "Untitled"


def build_song_folder(midi_path, out_dir, info: SongInfo, ride="green", shift_bars=0,
                      fill_every=4, song_audio=None, drums_audio=None, album_art=None, starts_at=None) -> ChartResult:
    """Write notes.chart + song.ini (+ audio/art) into out_dir. Refuses to write
    anything if the chart fails validation."""
    result = make_chart(midi_path, info, ride, shift_bars, fill_every, starts_at)
    if not result.ok:
        result.report.append("FAILED validation - nothing was written.")
        return result

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "notes.chart").write_text(result.text, encoding="utf-8")
    (out_dir / "song.ini").write_text(
        render_song_ini(info.name, info.artist, info.album, info.genre, info.year, info.charter),
        encoding="utf-8")
    result.report += ["", f"Wrote notes.chart and song.ini to {out_dir}"]

    if song_audio:
        result.report.append(install_audio(song_audio, out_dir, "song"))
    if drums_audio:
        result.report.append(install_audio(drums_audio, out_dir, "drums"))
    if album_art:
        art = Path(album_art)
        shutil.copyfile(art, out_dir / f"album{art.suffix.lower()}")
        result.report.append(f"Copied {art.name} -> album{art.suffix.lower()}")

    leftovers = [p.name for p in out_dir.glob("*.wav")]
    if leftovers:
        result.warnings.append(f"Remove these WAVs from the song folder or the game plays them "
                               f"twice: {', '.join(leftovers)}")
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description="Drum MIDI -> Clone Hero Pro Drums song folder")
    p.add_argument("midi")
    p.add_argument("--out", required=True, help="song folder to create")
    p.add_argument("--name", default="Unknown")
    p.add_argument("--artist", default="Unknown")
    p.add_argument("--album", default="")
    p.add_argument("--genre", default="rock")
    p.add_argument("--year", default="")
    p.add_argument("--charter", default="")
    p.add_argument("--ride", choices=("green", "blue"), default="green")
    p.add_argument("--starts-at", type=float, metavar="SECONDS", help="when the first drum is heard in the audio")
    p.add_argument("--shift-bars", type=int, help="bars to add before the MIDI (worked out from --starts-at)")
    p.add_argument("--fill-every", type=int, default=4)
    p.add_argument("--song-audio")
    p.add_argument("--drums-audio")
    p.add_argument("--album-art")
    a = p.parse_args(argv)
    info = SongInfo(a.name, a.artist, a.album, a.genre, a.year, a.charter)
    bars = a.shift_bars
    if bars is None:
        bars = intro_bars(a.starts_at, midi_summary(a.midi)) if a.starts_at else 0
    r = build_song_folder(a.midi, a.out, info, a.ride, bars, a.fill_every,
                          a.song_audio, a.drums_audio, a.album_art, a.starts_at)
    print("\n".join(r.report))
    for w in r.warnings:
        print("WARNING:", w)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
