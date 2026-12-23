"""
Chartbeat - GUI front end.

Run with `python chartbeat_gui.py`, or build a portable Windows .exe with build_exe.bat.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

import chartbeat_core as core
from ui_assets import LOGO
from ui_theme import Theme, enable_dpi_awareness, mix

APP_TITLE = "Chartbeat - Drum MIDI to Clone Hero"
CONFIG_NAME = "chartbeat_config.json"
DEFAULT_SONGS = Path.home() / "Documents" / "Clone Hero" / "Songs"

# Same family as Kitbeat (https://nagy354.github.io/kitbeat/)
PALETTE = {
    "bg": "#0e1014", "card": "#161920", "field": "#0b0d11", "line": "#262b36",
    "text": "#e7e9ef", "dim": "#8b92a4", "accent": "#ff5a36", "on_accent": "#220a04",
    "ok": "#3ccf8e", "warn": "#f0b94a", "err": "#ff7b6b",
}
LANES = (core.RED, core.YEL, core.BLU, core.GRN)
GEMS = {core.RED: "#f0433a", core.YEL: "#ffd23f", core.BLU: "#3f8cff", core.GRN: "#3ad07a"}
LANE_H, BEAT_W, HEAD_H = 21, 54, 18         # chart preview, design pixels
NO_MIDI = "Pick a drum MIDI to see its chart here"
LEGEND = "Orange lines are kicks, round notes are cymbals, square notes are drums."
EMPTY_LOG = "A summary of the chart shows up here."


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
        self.withdraw()                     # show it once it's fully drawn
        self.title(APP_TITLE)
        self.ui = Theme(self, PALETTE, LOGO, size=(860, 810), smallest=(780, 700))

        # The worker thread never touches widgets; it posts messages here.
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._worker: threading.Thread | None = None
        self._summary: dict | None = None
        self._drawn_width = 0
        self._midi: tuple | None = None     # (resolution, events, beats per bar) for the preview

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
        self.tempo_info = tk.StringVar(value=LEGEND)
        self.status_var = tk.StringVar(value="")

        self.intro_var.trace_add("write", lambda *_: self._update_shift_from_intro())
        self.ride_var.trace_add("write", lambda *_: self._draw_chart())
        drum = lambda lane, radius: self.ui.rounded(14, radius, GEMS[lane], PALETTE["field"], cut=True)
        self._gems = {(lane, cymbal): drum(lane, 7 if cymbal else 3.5) for lane in LANES for cymbal in (True, False)}
        self._build()
        self.after(100, self._drain_queue)
        self.deiconify()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        ui, s = self.ui, self.ui.s
        page = ttk.Frame(self, padding=(s(22), s(14), s(22), s(16)))
        page.pack(fill="both", expand=True)
        gap = s(11)

        # header: same wordmark style as Kitbeat
        head = ttk.Frame(page)
        head.pack(fill="x", pady=(0, s(12)))
        tk.Label(head, image=ui.logo(48), bg=PALETTE["bg"], bd=0).pack(side="left", padx=(0, s(14)))
        words = ttk.Frame(head)
        words.pack(side="left")
        name = ttk.Frame(words)
        name.pack(anchor="w")
        ttk.Label(name, text="Chart", style="Title.TLabel").pack(side="left")
        ttk.Label(name, text="beat", style="Title.TLabel", foreground=PALETTE["accent"]).pack(side="left")
        ttk.Label(words, text="Turns a drum MIDI into a Clone Hero Pro Drums song",
                  style="Dim.TLabel").pack(anchor="w")

        # drum MIDI, with a preview of the Expert chart
        src, box = ui.card(page, "Drum MIDI")
        src.pack(fill="x", pady=(0, gap))
        box.columnconfigure(0, weight=1)
        self.midi_entry = ttk.Entry(box, textvariable=self.midi_var)
        self.midi_entry.grid(row=0, column=0, sticky="ew")
        ttk.Button(box, text="Browse…", command=self._browse_midi).grid(row=0, column=1, padx=(s(8), 0))
        self.chart = tk.Canvas(box, height=s(HEAD_H + LANE_H * 4), bg=PALETTE["field"], bd=0,
                               highlightthickness=0, xscrollincrement=1)
        self.chart.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(s(9), 0))
        self.chart_bar = ttk.Scrollbar(box, orient="horizontal", command=self.chart.xview)
        self.chart.configure(xscrollcommand=self._chart_moved)
        self.chart_bar.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.chart.bind("<Configure>", self._chart_resized)
        self.chart.bind("<Button-1>", self._chart_press)
        self.chart.bind("<B1-Motion>", lambda e: self.chart.scan_dragto(e.x, 0, gain=1))
        self.chart.bind("<MouseWheel>", lambda e: self.chart.xview_scroll(-e.delta, "units"))
        ttk.Label(box, textvariable=self.tempo_info, style="Dim.In.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(s(4), 0))

        # song details | chart options
        two = ttk.Frame(page)
        two.pack(fill="x", pady=(0, gap))
        two.columnconfigure((0, 1), weight=1, uniform="half")
        row = s(3)

        def label(parent, r, text, column=0):
            ttk.Label(parent, text=text, style="In.TLabel").grid(
                row=r, column=column, sticky="w", padx=(0 if column == 0 else s(14), s(10)))

        song, form = ui.card(two, "Song")
        song.grid(row=0, column=0, sticky="nsew", padx=(0, gap // 2))
        form.columnconfigure((1, 3), weight=1)
        self.name_entry = ttk.Entry(form, textvariable=self.name_var)
        self.artist_entry = ttk.Entry(form, textvariable=self.artist_var)
        for r, (text, entry) in enumerate((("Title", self.name_entry), ("Artist", self.artist_entry))):
            label(form, r, text)
            entry.grid(row=r, column=1, columnspan=3, sticky="ew", pady=row)
        for r, column, text, var in ((2, 0, "Album", self.album_var), (2, 2, "Year", self.year_var),
                                     (3, 0, "Genre", self.genre_var), (3, 2, "Charter", self.charter_var)):
            label(form, r, text, column)
            ttk.Entry(form, textvariable=var, width=8).grid(row=r, column=column + 1, sticky="ew", pady=row)

        opts, form = ui.card(two, "Chart")
        opts.grid(row=0, column=1, sticky="nsew", padx=(gap - gap // 2, 0))
        form.columnconfigure(2, weight=1)
        label(form, 0, "Ride on")
        ride = ttk.Frame(form, style="In.TFrame")
        ride.grid(row=0, column=1, columnspan=2, sticky="w", pady=row)
        for text, value in (("Green", "green"), ("Blue", "blue")):
            ttk.Radiobutton(ride, text=text, value=value, variable=self.ride_var,
                            style="In.TRadiobutton").pack(side="left")
        ttk.Label(ride, text="crash on the other", style="Dim.In.TLabel").pack(side="left")
        for r, (text, var, hint) in enumerate((
                ("Drums start at", self.intro_var, "seconds into the audio"),
                ("Intro shift", self.shift_var, "bars, worked out from the start"),
                ("Drum fill every", self.fill_var, "bars")), start=1):
            label(form, r, text)
            ttk.Entry(form, textvariable=var, width=6).grid(row=r, column=1, sticky="w", pady=row)
            ttk.Label(form, text=hint, style="Dim.In.TLabel").grid(row=r, column=2, sticky="w", padx=(s(9), 0))

        # files
        out, form = ui.card(page, "Files", "Audio and art are optional")
        out.pack(fill="x", pady=(0, gap))
        form.columnconfigure((1, 4), weight=1, uniform="file")
        self.songs_entry = ttk.Entry(form, textvariable=self.songs_dir_var)
        for i, (text, var, command) in enumerate((
                ("Song audio", self.song_audio_var, lambda: self._browse_file(self.song_audio_var, "audio")),
                ("Drum stem", self.drums_audio_var, lambda: self._browse_file(self.drums_audio_var, "audio")),
                ("Album art", self.art_var, lambda: self._browse_file(self.art_var, "image")),
                ("Songs folder", self.songs_dir_var, self._browse_songs_dir))):
            r, c = divmod(i, 2)
            label(form, r, text, c * 3)
            entry = self.songs_entry if var is self.songs_dir_var else ttk.Entry(form, textvariable=var)
            entry.grid(row=r, column=c * 3 + 1, sticky="ew", pady=row)
            ttk.Button(form, text="Browse…", command=command).grid(row=r, column=c * 3 + 2, padx=(s(8), 0))

        # action
        act = ttk.Frame(page)
        act.pack(fill="x", pady=(0, gap))
        self.make_btn = ttk.Button(act, text="Create song folder", style="Accent.TButton", command=self._start)
        self.make_btn.pack(side="right")
        self.status = ttk.Label(act, textvariable=self.status_var, style="Dim.TLabel")
        self.status.pack(side="left")

        self.log = ui.log(page, EMPTY_LOG, height=4)
        self._set_status("Pick a drum MIDI to start.")

    def _set_status(self, text: str, colour: str = "dim") -> None:
        self.status_var.set(text)
        self.status.configure(foreground=PALETTE[colour])

    # ------------------------------------------------------- chart preview
    def _chart_resized(self, event) -> None:
        """Only redraw when the drawing is narrower than its new space."""
        if not self._midi or event.width > self._drawn_width:
            self._draw_chart()

    def _chart_moved(self, first: str, last: str) -> None:
        self.chart_bar.set(first, last)
        self.chart_bar.state(["disabled" if float(last) - float(first) >= .999 else "!disabled"])

    def _chart_press(self, event) -> None:
        if self._midi:
            self.chart.scan_mark(event.x, 0)
        else:
            self._browse_midi()

    def _draw_chart(self) -> None:
        """The Expert chart on its side: time runs left to right, kicks are the
        orange lines, cymbals are round and drums are square."""
        c, ui, s = self.chart, self.ui, self.ui.s
        c.delete("all")
        width, top, lane = max(c.winfo_width(), 10), s(HEAD_H), s(LANE_H)
        bottom = top + lane * 4
        grid = PALETTE["line"]
        if not self._midi:
            for i in range(5):
                c.create_line(0, top + i * lane, width, top + i * lane, fill=grid)
            words = c.create_text(width // 2, top + lane * 2, text=NO_MIDI, font=ui.font(13), fill=PALETTE["dim"])
            x1, y1, x2, y2 = c.bbox(words)
            c.create_rectangle(x1 - s(10), y1, x2 + s(10), y2, fill=PALETTE["field"], width=0)
            c.tag_raise(words)
            c.configure(scrollregion=(0, 0, width, bottom), cursor="hand2")
            return

        res, events, beats = self._midi
        notes, _ = core.to_lanes(events, core.build_map(self.ride_var.get()))
        beat_w, left = s(BEAT_W), s(16)
        x_of = lambda tick: left + tick * beat_w / res
        total = int(max(notes, default=0) // res) + 1
        total += -total % beats
        end = max(width, int(x_of(total * res)) + left)
        for b in range(total + 1):
            is_bar, x = b % beats == 0, x_of(b * res)
            c.create_line(x, top - (s(5) if is_bar else 0), x, bottom,
                          fill=mix(grid, PALETTE["text"], .25) if is_bar else grid)
            if is_bar and b < total:
                c.create_text(x + s(5), top - s(9), text=str(b // beats + 1), anchor="w",
                              font=ui.font(11), fill=PALETTE["dim"])
        for i in range(5):
            c.create_line(0, top + i * lane, end, top + i * lane, fill=grid)
        self._drawn_width = end
        half = s(2)
        for tick, lanes in notes.items():
            if core.KICK in lanes:
                x = x_of(tick)
                c.create_rectangle(x - half, top + 1, x + half, bottom, fill=PALETTE["accent"], width=0)
        for tick, lanes in notes.items():
            for row, lane_id in enumerate(LANES):
                if lane_id in lanes:
                    c.create_image(x_of(tick), top + lane * row + lane // 2,
                                   image=self._gems[lane_id, lanes[lane_id] is not None])
        c.configure(scrollregion=(0, 0, end, bottom), cursor="fleur" if end > width else "")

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
            res, events, _tempos, _sigs = core.read_midi(path)
        except Exception as exc:  # noqa: BLE001
            self._summary = self._midi = None
            self.tempo_info.set(LEGEND)
            self._set_status(f"Could not read that MIDI: {exc}", "err")
            self._draw_chart()
            return
        self._midi = (res, events, self._summary["beats_per_bar"])
        self.chart.xview_moveto(0)
        self._draw_chart()
        self._set_status("Check the song details, then create the folder.")
        s = self._summary
        self.tempo_info.set(f"{s['bpm']:.2f} BPM, {s['beats_per_bar']}/4, one bar = "
                            f"{s['bar_seconds']:.3f} s, {self._count(s['tempo_changes'] - 1, 'tempo change')}")
        if not self.name_var.get():
            stem = Path(path).stem.replace("_", " ")
            if " - " in stem:
                artist, title = stem.split(" - ", 1)
                self.artist_var.set(artist.strip())
                self.name_var.set(title.strip())
            else:
                self.name_var.set(stem)
        self._update_shift_from_intro()

    @staticmethod
    def _count(n: int, noun: str) -> str:
        return f"{n or 'no'} {noun}{'' if n == 1 else 's'}"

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
                    line = args[0]
                    tag = ("warn" if line.startswith("WARNING") else
                           "err" if line.startswith(("ERROR", "FAILED")) else
                           "ok" if line.lstrip().startswith(("Done", "Wrote", "Copied")) else "")
                    self.log.configure(state="normal")
                    self.log.insert("end", line + "\n", tag)
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "finished":
                    self.make_btn.configure(state="normal")
                    if args:
                        self._set_status(*args)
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
            self._set_status(error, "err")
            field = (self.midi_entry if "MIDI" in error else self.songs_entry if "Songs folder" in error
                     else self.artist_entry if self.name_var.get().strip() else self.name_entry)
            if "File not found" not in error and "whole number" not in error and "at least" not in error:
                field.focus_set()
            return
        save_config({"charter": self.charter_var.get(), "ride": self.ride_var.get(),
                     "songs_dir": self.songs_dir_var.get()})
        self.make_btn.configure(state="disabled")
        self.ui.set_log(self.log, "")
        self._set_status("Creating the song folder…")
        # Read the form here: Tkinter variables belong to the main thread.
        self._worker = threading.Thread(target=self._run, args=(self._form(),), daemon=True)
        self._worker.start()

    def _form(self) -> dict:
        text = lambda var: var.get().strip()
        return {
            "midi": text(self.midi_var),
            "info": core.SongInfo(text(self.name_var), text(self.artist_var), text(self.album_var),
                                  text(self.genre_var), text(self.year_var), text(self.charter_var)),
            "ride": self.ride_var.get(),
            "shift": int(self.shift_var.get()),
            "fill": int(self.fill_var.get()),
            "songs_dir": Path(text(self.songs_dir_var)),
            "song_audio": text(self.song_audio_var) or None,
            "drums_audio": text(self.drums_audio_var) or None,
            "art": text(self.art_var) or None,
        }

    def _run(self, form: dict) -> None:
        outcome = ("The song folder wasn't created. See the list below.", "err")
        try:
            info = form["info"]
            folder = form["songs_dir"] / core.safe_folder_name(f"{info.artist} - {info.name}")
            result = core.build_song_folder(
                form["midi"], folder, info, form["ride"], form["shift"], form["fill"],
                form["song_audio"], form["drums_audio"], form["art"])
            for line in filter(None, result.report):
                self._log(line)
            for w in result.warnings:
                self._log("WARNING: " + w)
            if result.ok:
                outcome = ("Done. In Clone Hero: Settings > General > Scan Songs.", "ok")
                if os.name == "nt":
                    os.startfile(folder)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self._log(f"ERROR: {exc}")
        finally:
            self._queue.put(("finished", *outcome))


def main() -> None:
    enable_dpi_awareness("Nagy354.Chartbeat")
    App().mainloop()


if __name__ == "__main__":
    main()
