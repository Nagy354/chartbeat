import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import chartbeat_core as core
from make_test_midi import make, make_grid


@pytest.fixture
def midi(tmp_path):
    p = tmp_path / "Test Artist - Test Song.mid"
    make(p)
    return p


def block(text, name):
    return re.search(r"\[" + name + r"\]\s*\{(.*?)\n\}", text, re.S).group(1)


def test_chart_validates_and_has_all_difficulties(midi):
    r = core.make_chart(midi, core.SongInfo("Test Song", "Test Artist", charter="Nagy"))
    assert r.ok, r.report
    for d in ("ExpertDrums", "HardDrums", "MediumDrums", "EasyDrums"):
        assert r.counts[d] > 0
    assert r.counts["ExpertDrums"] > r.counts["HardDrums"] > r.counts["MediumDrums"] > r.counts["EasyDrums"]
    assert r.counts["fills"] > 0 and r.counts["star_power"] > 0


def test_every_block_has_ascending_ticks(midi):
    text = core.make_chart(midi, core.SongInfo(), shift_bars=12).text
    for name, body in re.findall(r"\[(.+?)\]\s*\{(.*?)\n\}", text, re.S):
        if name == "Song" or not body.strip():
            continue
        ticks = [int(l.split("=")[0]) for l in body.strip().splitlines()]
        assert ticks == sorted(ticks), name


def test_ride_green_crash_blue_and_toms(midi):
    expert = block(core.make_chart(midi, core.SongInfo(), ride="green").text, "ExpertDrums")
    assert "N 68 0" in expert          # ride -> green cymbal
    assert "N 67 0" in expert          # crash -> blue cymbal
    assert "N 66 0" in expert          # hi-hat -> yellow cymbal
    # a tom-only tick (floor tom, last 16th of the fill) has a lane note but no cymbal flag
    res, bar = 480, 1920
    tom_tick = 3 * bar + 3 * res + 3 * res // 4
    lines = [l.strip() for l in expert.splitlines() if l.strip().startswith(f"{tom_tick} =")]
    assert f"{tom_tick} = N 4 0" in lines and f"{tom_tick} = N 68 0" not in lines


def test_ride_blue_swaps_lanes(midi):
    expert = block(core.make_chart(midi, core.SongInfo(), ride="blue").text, "ExpertDrums")
    first_bar_ride = 8 * 1920          # ride starts at bar 8, which also has a crash
    lines = [l.strip() for l in expert.splitlines() if l.strip().startswith(f"{first_bar_ride} =")]
    assert f"{first_bar_ride} = N 67 0" in lines and f"{first_bar_ride} = N 68 0" in lines


def test_shift_moves_notes_by_whole_bars(midi):
    plain = block(core.make_chart(midi, core.SongInfo()).text, "ExpertDrums")
    shifted = block(core.make_chart(midi, core.SongInfo(), shift_bars=12).text, "ExpertDrums")
    first = lambda b: int(b.strip().splitlines()[0].split("=")[0])
    assert first(shifted) - first(plain) == 12 * 1920


def test_unmapped_notes_warn(midi):
    r = core.make_chart(midi, core.SongInfo())
    assert any("39" in w for w in r.warnings)


def test_bars_for_intro():
    assert core.bars_for_intro(20.571, 140) == 12
    assert core.bars_for_intro(0, 120) == 0


def ticks(text, name, lane):
    return [int(l.split("=")[0]) for l in block(text, name).strip().splitlines() if f"N {lane} 0" in l]


def test_six_eight(tmp_path):
    starts = make_grid(tmp_path / "s.mid", [(6, 8, 12)])
    assert starts[1] == 3 * 480                         # a 6/8 bar is three quarters long, not six
    r = core.make_chart(tmp_path / "s.mid", core.SongInfo(), shift_bars=2)
    assert "0 = TS 6 3" in block(r.text, "SyncTrack") and r.ok
    assert ticks(r.text, "ExpertDrums", 0)[0] == 2 * starts[1]
    assert set(ticks(r.text, "MediumDrums", 2)) <= {2 * starts[1] + n * 720 for n in range(24)}  # the two felt beats
    s = core.midi_summary(tmp_path / "s.mid")
    assert s["signature"] == (6, 8) and s["bar_seconds"] == 1.5


def test_bars_follow_signature_changes(tmp_path):
    starts = make_grid(tmp_path / "s.mid", [(4, 4, 3), (7, 8, 4), (2, 4, 1), (4, 4, 8)])
    res, events, _tempos, sigs = core.read_midi(tmp_path / "s.mid")
    bars = core.bar_list(sigs, res, max(events))
    assert [b.start for b in bars[:len(starts)]] == starts
    r = core.make_chart(tmp_path / "s.mid", core.SongInfo())
    sync = block(r.text, "SyncTrack")
    assert f"{starts[3]} = TS 7 3" in sync and f"{starts[7]} = TS 2\n" in sync + "\n" and r.ok
    assert set(starts) & set(ticks(r.text, "EasyDrums", 0)) >= {starts[0], starts[3], starts[8]}  # beat one survives
    fills = [int(l.split("=")[0]) for l in block(r.text, "ExpertDrums").splitlines() if "S 64" in l]
    assert fills and all(f - bars[core.bar_at(bars, f)].start == bars[core.bar_at(bars, f)].length // 2 for f in fills)


def first_drum_heard(text, res=480):
    """Play the chart's own tempo markers up to its first Expert note."""
    tempos = [(int(l.split("=")[0]), int(l.split("B")[1]) / 1000) for l in block(text, "SyncTrack").splitlines() if " B " in l]
    note = next(l for l in block(text, "ExpertDrums").splitlines() if " N " in l)
    return core.seconds_at(int(note.split("=")[0]), tempos, res)


@pytest.mark.parametrize("starts_at", [0.31, 2.0, 6.2, 9.87, 20.571, 63.4])
def test_first_drum_lands_on_time(midi, starts_at):
    bars = core.intro_bars(starts_at, core.midi_summary(midi))
    r = core.make_chart(midi, core.SongInfo(), shift_bars=bars, starts_at=starts_at)
    assert r.ok and abs(first_drum_heard(r.text) - starts_at) < .005
    assert ticks(r.text, "ExpertDrums", 0)[0] == bars * 1920        # still whole bars


def test_no_extra_tempo_when_the_bars_already_fit(midi):
    fits = core.make_chart(midi, core.SongInfo(), shift_bars=12, starts_at=20.571).text
    assert fits == core.make_chart(midi, core.SongInfo(), shift_bars=12).text


def test_midi_with_its_own_intro(tmp_path):
    make_grid(tmp_path / "s.mid", [(4, 4, 8)])                      # 120 BPM, drums from the first beat
    import mido
    mf = mido.MidiFile(tmp_path / "s.mid")
    next(m for m in mf.tracks[0] if m.type == "note_on").time += 4 * 1920     # now four bars (8 s) of rest first
    mf.save(tmp_path / "late.mid")
    s = core.midi_summary(tmp_path / "late.mid")
    assert s["first_drum"] == 8.0 and core.intro_bars(8.0, s) == 0
    r = core.make_chart(tmp_path / "late.mid", core.SongInfo(), shift_bars=core.intro_bars(11.3, s), starts_at=11.3)
    assert abs(first_drum_heard(r.text) - 11.3) < .005
    early = core.make_chart(tmp_path / "late.mid", core.SongInfo(), starts_at=3.0)
    assert any("longer intro" in w for w in early.warnings)


def test_song_folder_and_ini(midi, tmp_path):
    out = tmp_path / "Songs" / "Test Artist - Test Song"
    r = core.build_song_folder(midi, out, core.SongInfo("Test Song", "Test Artist", charter="Nagy"))
    assert r.ok
    ini = (out / "song.ini").read_text()
    assert "pro_drums = True" in ini and "charter = Nagy" in ini
    assert "delay" not in ini and "song_length" not in ini
    assert (out / "notes.chart").read_text().startswith("[Song]")


@pytest.mark.skipif(core.find_ffmpeg() is None, reason="ffmpeg not installed")
def test_audio_conversion_and_wav_warning(midi, tmp_path):
    wav = tmp_path / "song.wav"
    subprocess.run([core.find_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=1", str(wav)], check=True)
    out = tmp_path / "out"
    out.mkdir()
    (out / "drums.wav").write_bytes(b"x")
    r = core.build_song_folder(midi, out, core.SongInfo(), song_audio=wav)
    assert (out / "song.ogg").stat().st_size > 0
    assert any("drums.wav" in w for w in r.warnings)


def test_safe_folder_name():
    assert core.safe_folder_name('AC/DC - Back: In "Black"?') == "ACDC - Back In Black"


def test_cli(midi, tmp_path):
    out = tmp_path / "cli"
    assert core.main([str(midi), "--out", str(out), "--name", "T", "--artist", "A"]) == 0
    assert (out / "notes.chart").exists()
