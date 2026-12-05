"""
Chart Maker core: drum MIDI -> Clone Hero Pro Drums song folder.

No GUI imports here, so it can be tested headlessly and used from the command line:

    python chartmaker_core.py song.mid --out "Songs/Artist - Title" \
        --name "Title" --artist "Artist" --charter "Nagy" --ride green --shift-bars 12

Rules this encodes (each one cost real debugging time):
  * .chart cymbal flags 66/67/68 mark yellow/blue/green as CYMBALS.
    This is the OPPOSITE of .mid, where 110/111/112 mark them as toms.
  * Every [Block] must have ASCENDING tick values. One line out of order and
    Clone Hero silently drops the song from the library with no error.
  * Never write the song.ini `delay` tag (deprecated, breaks stem alignment).
    Intros are handled by shifting the chart by whole bars instead.
  * Never write `song_length`; the game reads it from the audio.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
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
    events, tempos, sigs = defaultdict(set), [], []
    for track in mf.tracks:
        t = 0
        for msg in track:
            t += msg.time
            if msg.type == "set_tempo":
                tempos.append((t, 60_000_000 / msg.tempo))
            elif msg.type == "time_signature":
                sigs.append((t, msg.numerator))
            elif msg.type == "note_on" and msg.velocity > 0:
                events[t].add(msg.note)
    if not tempos:
        tempos = [(0, 120.0)]
    if not sigs:
        sigs = [(0, 4)]
    return res, events, sorted(set(tempos)), sorted(set(sigs))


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


def reduce_chart(src, grid, hat_grid, kick_gap, snare_gap, unstack_hat):
    by_lane = defaultdict(dict)
    for t, lanes in src.items():
        for lane, flag in lanes.items():
            by_lane[lane][t] = flag
    out = defaultdict(dict)
    for lane, hits in by_lane.items():
        g = hat_grid if lane == YEL else grid
        ticks = {t for t in hits if t % g == 0}
        if lane == KICK:
            ticks = thin(ticks, kick_gap)
        elif lane == RED:
            ticks = thin(ticks, snare_gap)
        for t in ticks:
            out[t][lane] = hits[t]
    if unstack_hat:
        for lanes in out.values():
            if RED in lanes and YEL in lanes:
                del lanes[YEL]
    return out


def place_fills(notes, res, bar, every=4):
    """One fill per `every` bars, half a bar long, only where the next bar has a
    note near beat one (otherwise there's nothing to activate on)."""
    if not notes:
        return []
    nbars = max(notes) // bar + 1
    has = lambda b: any(b * bar <= t < (b + 1) * bar for t in notes)
    lands = lambda b: any(b * bar <= t < b * bar + res // 2 for t in notes)
    return [(b * bar + bar // 2, bar // 2)
            for b in range(nbars)
            if (b + 1) % every == 0 and has(b) and lands(b + 1)]


def place_sp(fills, bar, span=4):
    sp = []
    for i, (ftick, _) in enumerate(fills):
        if i % 2 or ftick - span * bar < 0:
            continue
        start = ftick - span * bar
        if any(s <= start < s + l for s, l in sp):
            continue
        sp.append((start, ftick - start))
    return sp


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

def render_chart(meta, res, tempos, sigs, diffs, fills, sp, shift) -> str:
    def block(name, rows):
        body = "\n".join(f"  {t} = {e}" for t in sorted(rows) for e in sorted(rows[t]))
        return f"[{name}]\n{{\n{body}\n}}"

    out = ["[Song]\n{"]
    for k, v in meta.items():
        out.append(f'  {k} = "{v}"' if isinstance(v, str) else f"  {k} = {v}")
    out.append(f"  Resolution = {res}\n}}")

    sync = defaultdict(list)
    for t, n in sigs:
        sync[t + shift if t else 0].append(f"TS {n}")
    for t, b in tempos:
        sync[t + shift if t else 0].append(f"B {round(b * 1000)}")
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
    bpm, beats = tempos[0][1], sigs[0][1]
    return {"bpm": bpm, "beats_per_bar": beats, "resolution": res,
            "bar_seconds": beats * 60 / bpm, "tempo_changes": len(tempos)}


def bars_for_intro(seconds: float, bpm: float, beats_per_bar: int = 4) -> int:
    """How many whole bars fit before the drums enter."""
    return max(0, round(seconds / (beats_per_bar * 60 / bpm)))


def make_chart(midi_path, info: SongInfo, ride="green", shift_bars=0, fill_every=4) -> ChartResult:
    res, events, tempos, sigs = read_midi(midi_path)
    bar = res * sigs[0][1]
    expert, unmapped = to_lanes(events, build_map(ride))
    warnings = []
    if unmapped:
        warnings.append(f"Unmapped MIDI notes ignored: {unmapped}")
    if not expert:
        warnings.append("No drum notes found - is this a drum MIDI (General MIDI channel 10)?")

    diffs = [
        ("ExpertDrums", expert),
        ("HardDrums",   reduce_chart(expert, res // 4, res // 2, res // 2, res // 2, True)),
        ("MediumDrums", reduce_chart(expert, res // 2, res,      res,      res,      True)),
        ("EasyDrums",   reduce_chart(expert, res,      res * 2,  res * 2,  res * 2,  True)),
    ]
    fills = place_fills(expert, res, bar, fill_every)
    sp = place_sp(fills, bar)
    shift = shift_bars * bar

    meta = {"Name": info.name, "Artist": info.artist, "Charter": info.charter,
            "Album": info.album, "Year": info.year, "Offset": 0, "Player2": "bass",
            "Difficulty": 0, "PreviewStart": 0, "PreviewEnd": 0,
            "Genre": info.genre, "MediaType": "cd", "MusicStream": "song.ogg"}

    text = render_chart(meta, res, tempos, sigs, diffs, fills, sp, shift)
    ok, report = validate(text)

    bpm = tempos[0][1]
    counts = {n: sum(len(v) for v in d.values()) for n, d in diffs}
    counts.update(fills=len(fills), star_power=len(sp))
    summary = [
        f"{info.name} - {info.artist}",
        f"{bpm:.2f} BPM start, {len(tempos)} tempo change(s), {sigs[0][1]}/4, resolution {res}",
        f"Intro shift: {shift_bars} bars = {shift} ticks = {shift / (bpm / 60 * res):.3f} s",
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
                      fill_every=4, song_audio=None, drums_audio=None, album_art=None) -> ChartResult:
    """Write notes.chart + song.ini (+ audio/art) into out_dir. Refuses to write
    anything if the chart fails validation."""
    result = make_chart(midi_path, info, ride, shift_bars, fill_every)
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
    p.add_argument("--shift-bars", type=int, default=0)
    p.add_argument("--fill-every", type=int, default=4)
    p.add_argument("--song-audio")
    p.add_argument("--drums-audio")
    p.add_argument("--album-art")
    a = p.parse_args(argv)
    info = SongInfo(a.name, a.artist, a.album, a.genre, a.year, a.charter)
    r = build_song_folder(a.midi, a.out, info, a.ride, a.shift_bars, a.fill_every,
                          a.song_audio, a.drums_audio, a.album_art)
    print("\n".join(r.report))
    for w in r.warnings:
        print("WARNING:", w)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main())
