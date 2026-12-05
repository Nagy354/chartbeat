"""
Chart Maker - GUI front end.

Run with `python chartmaker_gui.py`, or build a portable Windows .exe with build_exe.bat.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import chartmaker_core as core

APP_TITLE = "Chart Maker - Drum MIDI to Clone Hero"
CONFIG_NAME = "chartmaker_config.json"
DEFAULT_SONGS = Path.home() / "Documents" / "Clone Hero" / "Songs"


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def load_config() -> dict:
    try:
        return json.loads((app_dir() / CONFIG_NAME).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(cfg: dict) -> None:
    try:
        (app_dir() / CONFIG_NAME).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except OSError:
        pass


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("720x720")
        self.minsize(620, 600)

        # The worker thread never touches widgets; it posts messages here.
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._worker: threading.Thread | None = None
        self._summary: dict | None = None

        cfg = load_config()
        self.midi_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.artist_var = tk.StringVar()
        self.album_var = tk.StringVar()
        self.genre_var = tk.StringVar(value="rock")
        self.year_var = tk.StringVar()
        self.charter_var = tk.StringVar(value=cfg.get("charter", ""))
        self.ride_var = tk.StringVar(value=cfg.get("ride", "green"))
        self.intro_var = tk.StringVar(value="0")
        self.shift_var = tk.StringVar(value="0")
        self.fill_var = tk.StringVar(value="4")
        self.song_audio_var = tk.StringVar()
        self.drums_audio_var = tk.StringVar()
        self.art_var = tk.StringVar()
        default_songs = str(DEFAULT_SONGS) if DEFAULT_SONGS.exists() else ""
        self.songs_dir_var = tk.StringVar(value=cfg.get("songs_dir", default_songs))
        self.tempo_info = tk.StringVar(value="Pick a MIDI to see its tempo.")

        self.intro_var.trace_add("write", lambda *_: self._update_shift_from_intro())
        self._build()
        self.after(100, self._drain_queue)

    # ------------------------------------------------------------------ UI
    def _row_file(self, parent, row, label, var, command):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", pady=2)
        ttk.Button(parent, text="Browse...", command=command).grid(row=row, column=2, padx=(4, 0))

    def _row_entry(self, parent, row, label, var, width=None):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
        e = ttk.Entry(parent, textvariable=var, width=width) if width else ttk.Entry(parent, textvariable=var)
        e.grid(row=row, column=1, sticky="w" if width else "ew", pady=2)
        return e

    def _build(self) -> None:
        pad = {"padx": 10, "pady": 4}

        src = ttk.LabelFrame(self, text="1. Drum MIDI")
        src.pack(fill="x", **pad)
        src.columnconfigure(1, weight=1)
        self._row_file(src, 0, "MIDI file:", self.midi_var, self._browse_midi)
        ttk.Label(src, textvariable=self.tempo_info, foreground="gray").grid(
            row=1, column=1, columnspan=2, sticky="w")

        meta = ttk.LabelFrame(self, text="2. Song details")
        meta.pack(fill="x", **pad)
        meta.columnconfigure(1, weight=1)
        self._row_entry(meta, 0, "Title:", self.name_var)
        self._row_entry(meta, 1, "Artist:", self.artist_var)
        self._row_entry(meta, 2, "Album:", self.album_var)
        self._row_entry(meta, 3, "Genre:", self.genre_var, 20)
        self._row_entry(meta, 4, "Year:", self.year_var, 8)
        self._row_entry(meta, 5, "Charter:", self.charter_var, 20)

        opts = ttk.LabelFrame(self, text="3. Chart options")
        opts.pack(fill="x", **pad)
        ttk.Label(opts, text="Ride on:").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(opts, text="Green (crash on blue)", value="green",
                        variable=self.ride_var).grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(opts, text="Blue (crash on green)", value="blue",
                        variable=self.ride_var).grid(row=0, column=2, sticky="w")
        ttk.Label(opts, text="Drums start at (s):").grid(row=1, column=0, sticky="w", pady=2)
        ttk.Entry(opts, textvariable=self.intro_var, width=8).grid(row=1, column=1, sticky="w")
        ttk.Label(opts, text="Intro shift (bars):").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Entry(opts, textvariable=self.shift_var, width=8).grid(row=2, column=1, sticky="w")
        ttk.Label(opts, text="when the drums enter in the audio; rounded to whole bars",
                  foreground="gray").grid(row=1, column=2, sticky="w")
        ttk.Label(opts, text="Fill every (bars):").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Entry(opts, textvariable=self.fill_var, width=8).grid(row=3, column=1, sticky="w")

        out = ttk.LabelFrame(self, text="4. Audio & output (audio optional)")
        out.pack(fill="x", **pad)
        out.columnconfigure(1, weight=1)
        self._row_file(out, 0, "Song audio:", self.song_audio_var,
                       lambda: self._browse_file(self.song_audio_var, "audio"))
        self._row_file(out, 1, "Drum stem:", self.drums_audio_var,
                       lambda: self._browse_file(self.drums_audio_var, "audio"))
        self._row_file(out, 2, "Album art:", self.art_var,
                       lambda: self._browse_file(self.art_var, "image"))
        self._row_file(out, 3, "Songs folder:", self.songs_dir_var, self._browse_songs_dir)

        self.make_btn = ttk.Button(self, text="Create song folder", command=self._start)
        self.make_btn.pack(pady=6)

        log_frame = ttk.Frame(self)
        log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log = tk.Text(log_frame, height=12, state="disabled", wrap="word",
                           font=("Consolas", 9))
        sb = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # --------------------------------------------------------------- events
    def _browse_midi(self) -> None:
        path = filedialog.askopenfilename(title="Select drum MIDI",
                                          filetypes=[("MIDI", "*.mid *.midi"), ("All files", "*.*")])
        if path:
            self.midi_var.set(path)
            self.load_midi(path)

    def load_midi(self, path: str) -> None:
        try:
            self._summary = core.midi_summary(path)
        except Exception as exc:  # noqa: BLE001
            self._summary = None
            self.tempo_info.set(f"Could not read MIDI: {exc}")
            return
        s = self._summary
        self.tempo_info.set(f"{s['bpm']:.2f} BPM, {s['beats_per_bar']}/4, one bar = "
                            f"{s['bar_seconds']:.3f} s, {s['tempo_changes']} tempo change(s)")
        if not self.name_var.get():
            stem = Path(path).stem.replace("_", " ")
            if " - " in stem:
                artist, title = stem.split(" - ", 1)
                self.artist_var.set(artist.strip())
                self.name_var.set(title.strip())
            else:
                self.name_var.set(stem)
        self._update_shift_from_intro()

    def _update_shift_from_intro(self) -> None:
        if not self._summary:
            return
        try:
            seconds = float(self.intro_var.get().replace(",", "."))
        except ValueError:
            return
        bars = core.bars_for_intro(seconds, self._summary["bpm"], self._summary["beats_per_bar"])
        self.shift_var.set(str(bars))

    def _browse_file(self, var, kind) -> None:
        types = ([("Audio", "*.ogg *.mp3 *.wav *.flac *.m4a *.opus")] if kind == "audio"
                 else [("Images", "*.png *.jpg *.jpeg")])
        path = filedialog.askopenfilename(filetypes=types + [("All files", "*.*")])
        if path:
            var.set(path)

    def _browse_songs_dir(self) -> None:
        path = filedialog.askdirectory(title="Select your Clone Hero Songs folder")
        if path:
            self.songs_dir_var.set(path)

    def _log(self, text: str) -> None:
        self._queue.put(("log", text))

    def _drain_queue(self, reschedule: bool = True) -> None:
        try:
            while True:
                kind, *args = self._queue.get_nowait()
                if kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", args[0] + "\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "finished":
                    self.make_btn.configure(state="normal")
        except queue.Empty:
            pass
        if reschedule:
            self.after(100, self._drain_queue)

    def validate_inputs(self) -> str | None:
        """Return an error message, or None if the form is usable."""
        if not Path(self.midi_var.get()).is_file():
            return "Choose a drum MIDI file."
        if not self.name_var.get().strip() or not self.artist_var.get().strip():
            return "Enter the song title and artist."
        for label, var in (("Intro shift", self.shift_var), ("Fill every", self.fill_var)):
            if not var.get().strip().isdigit():
                return f"{label} must be a whole number."
        if int(self.fill_var.get()) < 1:
            return "Fill every must be at least 1."
        if not self.songs_dir_var.get().strip():
            return "Choose your Clone Hero Songs folder."
        for var in (self.song_audio_var, self.drums_audio_var, self.art_var):
            if var.get().strip() and not Path(var.get()).is_file():
                return f"File not found: {var.get()}"
        return None

    def _start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        error = self.validate_inputs()
        if error:
            messagebox.showerror(APP_TITLE, error)
            return
        save_config({"charter": self.charter_var.get(), "ride": self.ride_var.get(),
                     "songs_dir": self.songs_dir_var.get()})
        self.make_btn.configure(state="disabled")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    def _run(self) -> None:
        try:
            info = core.SongInfo(self.name_var.get().strip(), self.artist_var.get().strip(),
                                 self.album_var.get().strip(), self.genre_var.get().strip(),
                                 self.year_var.get().strip(), self.charter_var.get().strip())
            folder = Path(self.songs_dir_var.get()) / core.safe_folder_name(
                f"{info.artist} - {info.name}")
            result = core.build_song_folder(
                self.midi_var.get(), folder, info, self.ride_var.get(),
                int(self.shift_var.get()), int(self.fill_var.get()),
                self.song_audio_var.get().strip() or None,
                self.drums_audio_var.get().strip() or None,
                self.art_var.get().strip() or None)
            for line in result.report:
                self._log(line)
            for w in result.warnings:
                self._log("WARNING: " + w)
            if result.ok:
                self._log("\nDone. Rescan songs in Clone Hero (Settings > General > Scan Songs).")
                if os.name == "nt":
                    os.startfile(folder)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self._log(f"ERROR: {exc}")
        finally:
            self._queue.put(("finished",))


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
