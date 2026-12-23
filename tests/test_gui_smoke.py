"""Opens the real window headlessly, exercises the form, closes it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest

tk = pytest.importorskip("tkinter")
import chartbeat_gui as gui
from make_test_midi import make


def test_gui(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "app_dir", lambda: tmp_path)
    try:
        app = gui.App()
    except tk.TclError as exc:
        pytest.skip(f"no display: {exc}")
    app.update()

    assert app.validate_inputs() == "Choose a drum MIDI file."

    midi = tmp_path / "Test Artist - Test Song.mid"
    make(midi)
    app.midi_var.set(str(midi))
    app.load_midi(str(midi))
    assert app.name_var.get() == "Test Song" and app.artist_var.get() == "Test Artist"
    assert "140.00 BPM" in app.tempo_info.get()

    app.update()
    notes = [i for i in app.chart.find_all() if app.chart.type(i) == "image"]
    assert len(notes) > 100, "the preview should show the chart"
    app.ride_var.set("blue")
    app.ride_var.set("green")

    app.fill_var.set("x")
    app._start()                       # a bad value is reported in the window, nothing starts
    assert "whole number" in app.status_var.get() and app._worker is None
    app.fill_var.set("4")

    app.intro_var.set("soon")
    assert "seconds" in (app.validate_inputs() or "")
    app.intro_var.set("20.571")
    assert app.shift_var.get() == "12"

    app.songs_dir_var.set(str(tmp_path / "Songs"))
    assert app.validate_inputs() is None

    app._run(app._form())              # run the job synchronously on this thread
    app._drain_queue(reschedule=False)
    log = app.log.get("1.0", "end")
    assert app.status_var.get().startswith("Done")
    assert "ascending=True" in log and "Wrote notes.chart" in log
    assert (tmp_path / "Songs" / "Test Artist - Test Song" / "notes.chart").exists()
    app.destroy()
