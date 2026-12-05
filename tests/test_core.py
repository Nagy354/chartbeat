import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import chartmaker_core as core
from make_test_midi import make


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
