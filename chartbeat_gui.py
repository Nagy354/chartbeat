"""
Chartbeat - GUI front end.

Run with `python chartbeat_gui.py`, or build a portable Windows .exe with build_exe.bat.
"""
from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

import chartbeat_core as core
from ui_assets import LOGO
from ui_theme import Theme, enable_dpi_awareness, segment

APP_TITLE = "Chartbeat - Drum MIDI to Clone Hero"
CONFIG_NAME = "chartbeat_config.json"
DEFAULT_SONGS = Path.home() / "Documents" / "Clone Hero" / "Songs"

# A page of drum sheet music. The noteheads use the pad colours, darkened a little for white paper.
PALETTE = {
    "bg": "#ffffff", "text": "#111111", "dim": "#5c5c5c", "line": "#8a8a8a",
    "accent": "#c7301b", "on_accent": "#ffffff", "ok": "#1d7a35", "warn": "#9a5a00", "err": "#c7301b",
}
FONTS = ("Times New Roman", "Liberation Serif", "DejaVu Serif")
PADS = {core.KICK: "#ec6a12", core.RED: "#d8251c", core.YEL: "#e5a900", core.BLU: "#1f66d6", core.GRN: "#1c9a46"}
# Where each drum sits on the staff: 0 is the bottom line, 8 the top line
STEPS = {(core.KICK, False): 1, (core.GRN, False): 3, (core.RED, False): 5, (core.BLU, False): 6,
         (core.YEL, False): 7, "ride": 8, (core.YEL, True): 9, "crash": 11}
GAP, STAFF_TOP, BEAT_W, STAFF_H = 11, 56, 58, 124       # design pixels
NO_MIDI = "Click here to choose a drum MIDI"
LEGEND = "Crosses are cymbals, round notes are drums. The colours are the pads you hit."
EMPTY_LOG = "What went into the song folder is listed here."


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
        self.ui = Theme(self, PALETTE, FONTS, LOGO, size=(900, 740), smallest=(800, 650))

        # The worker thread never touches widgets; it posts messages here.
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._worker: threading.Thread | None = None
        self._summary: dict | None = None
        self._drawn_width = 0
        self._midi: tuple | None = None     # (resolution, events, time signatures) for the preview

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
        self._heads = {(lane, cymbal): self._notehead(PADS[lane], cymbal)
                       for lane in PADS for cymbal in (True, False)}
        self._build()
        self.after(100, self._drain_queue)
        self.deiconify()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        ui, s = self.ui, self.ui.s
        page = tk.Frame(self, bg=PALETTE["bg"], padx=s(34), pady=s(20))
        page.pack(fill="both", expand=True)

        # The top of a score: tempo on the left, title in the middle, artist on the right
        head = ui.frame(page, fill="x")
        head.columnconfigure((0, 2), weight=1, uniform="side")
        head.columnconfigure(1, weight=2)
        self.name_entry = ui.line(head, self.name_var, 22, 31, justify="center")
        self.name_entry.grid(row=0, column=1, sticky="ew")
        ui.label(head, "Title", 14, "dim", "italic").grid(row=1, column=1)
        self.artist_entry = ui.line(head, self.artist_var, 12, 17, justify="right")
        self.artist_entry.grid(row=2, column=2, sticky="ew")
        ui.label(head, "Artist", 14, "dim", "italic").grid(row=3, column=2, sticky="e")
        tempo = ui.frame(head)
        tempo.grid(row=2, column=0, rowspan=2, sticky="w")
        quarter = ui.shape(s(13), s(23), (lambda x, y: self._oval(x, y, s(5.5), s(18), s(5)), PALETTE["text"]),
                           (lambda x, y: segment(x, y, s(9.6), s(2), s(9.6), s(17)) - s(.8), PALETTE["text"]))
        self.tempo_mark = tk.Label(tempo, image=quarter, bg=PALETTE["bg"], bd=0)
        self.bpm = ui.label(tempo, "", 18, "text", "bold")
        self.bpm.pack(side="left", padx=(s(4), 0))

        # The drum part
        self.chart = tk.Canvas(page, height=s(STAFF_H), bg=PALETTE["bg"], bd=0, highlightthickness=0, xscrollincrement=1)
        self.chart.pack(fill="x", pady=(s(4), 0))
        self.chart_bar = ttk.Scrollbar(page, orient="horizontal", command=self.chart.xview)
        self.chart.configure(xscrollcommand=self._chart_moved)
        self.chart_bar.pack(fill="x")
        self.chart.bind("<Configure>", self._chart_resized)
        self.chart.bind("<Button-1>", self._chart_press)
        self.chart.bind("<B1-Motion>", lambda e: self.chart.scan_dragto(e.x, 0, gain=1))
        self.chart.bind("<MouseWheel>", lambda e: self.chart.xview_scroll(-e.delta, "units"))
        ui.label(page, self.tempo_info, 14, "dim", "italic").pack(anchor="w", pady=(s(5), s(12)))

        def write(parent, row, column, text, var, width=10, command=None, hint=""):
            """A name, a line to write on, and a button or a few words after it."""
            ui.label(parent, text).grid(row=row, column=column, sticky="w", pady=s(5), padx=(0, s(10)))
            field = ui.line(parent, var, width)
            field.grid(row=row, column=column + 1, sticky="w" if hint else "ew", columnspan=1 if command or hint else 2)
            if command:
                ui.button(parent, "Choose…", command).grid(row=row, column=column + 2, padx=(s(10), 0))
            elif hint:
                ui.label(parent, hint, 14, "dim", "italic").grid(row=row, column=column + 2, sticky="w", padx=(s(8), 0))
            return field

        midi = ui.frame(page, fill="x")
        midi.columnconfigure(1, weight=1)
        self.midi_entry = write(midi, 0, 0, "Drum MIDI", self.midi_var, command=self._browse_midi)

        two = ui.frame(page, fill="x", pady=(s(8), 0))
        two.columnconfigure((0, 1), weight=1, uniform="half")
        left, right = ui.frame(two), ui.frame(two)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, s(22)))
        right.grid(row=0, column=1, sticky="nsew", padx=(s(22), 0))
        left.columnconfigure(1, weight=1)
        for r, (text, var) in enumerate((("Album", self.album_var), ("Year", self.year_var),
                                         ("Genre", self.genre_var), ("Charter", self.charter_var))):
            write(left, r, 0, text, var)

        right.columnconfigure(2, weight=1)
        ui.label(right, "Ride on").grid(row=0, column=0, sticky="w", pady=s(5), padx=(0, s(10)))
        ride = ui.frame(right)
        ride.grid(row=0, column=1, columnspan=2, sticky="w")
        for colour in ("green", "blue"):
            ttk.Radiobutton(ride, text=colour, value=colour, variable=self.ride_var).pack(side="left", padx=(0, s(12)))
        ui.label(ride, "crash goes on the other", 14, "dim", "italic").pack(side="left")
        write(right, 1, 0, "Drums start at", self.intro_var, 6, hint="seconds into the audio")
        write(right, 2, 0, "Intro shift", self.shift_var, 6, hint="bars, worked out from the start")
        write(right, 3, 0, "Drum fill every", self.fill_var, 6, hint="bars")

        files = ui.frame(page, fill="x", pady=(s(8), 0))
        files.columnconfigure((0, 1), weight=1, uniform="half")
        left, right = ui.frame(files), ui.frame(files)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, s(22)))
        right.grid(row=0, column=1, sticky="nsew", padx=(s(22), 0))
        left.columnconfigure(1, weight=1)
        right.columnconfigure(1, weight=1)
        audio, image = (lambda v: lambda: self._browse_file(v, "audio")), (lambda v: lambda: self._browse_file(v, "image"))
        write(left, 0, 0, "Song audio", self.song_audio_var, command=audio(self.song_audio_var))
        write(left, 1, 0, "Drum stem", self.drums_audio_var, command=audio(self.drums_audio_var))
        write(right, 0, 0, "Album art", self.art_var, command=image(self.art_var))
        self.songs_entry = write(right, 1, 0, "Songs folder", self.songs_dir_var, command=self._browse_songs_dir)

        # The end of the piece: a final barline, then what happened
        act = ui.frame(page, fill="x", pady=(s(16), s(12)))
        end = tk.Canvas(act, width=s(12), height=s(44), bg=PALETTE["bg"], bd=0, highlightthickness=0)
        end.create_rectangle(0, 0, s(1.5), s(44), fill=PALETTE["text"], width=0)
        end.create_rectangle(s(6), 0, s(12), s(44), fill=PALETTE["text"], width=0)
        end.pack(side="right", padx=(s(14), 0))
        self.make_btn = ui.button(act, "Create song folder", self._start, main=True)
        self.make_btn.pack(side="right")
        self.status = ui.label(act, self.status_var, 17)
        self.status.pack(side="left")

        self.log = ui.log(page, EMPTY_LOG, height=3)
        self.log.configure(tabs=(s(118), s(204), s(326)))
        self._set_status("Choose a drum MIDI to start.")

    def _set_status(self, text: str, colour: str = "text") -> None:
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

    @staticmethod
    def _oval(x, y, cx, cy, r) -> float:
        """Roughly the distance to a slightly tilted notehead."""
        dx, dy = x - cx, y - cy
        u, v = dx * .93 - dy * .36, dx * .36 + dy * .93
        return ((u / 1.12) ** 2 + (v / .80) ** 2) ** .5 - r

    def _notehead(self, colour: str, cymbal: bool) -> tk.PhotoImage:
        n = self.ui.s(15)
        m, a, w = n / 2, n * .27, n * .075
        cross = lambda x, y: min(segment(x, y, m - a, m - a, m + a, m + a), segment(x, y, m - a, m + a, m + a, m - a)) - w
        return self.ui.shape(n, n, (cross if cymbal else lambda x, y: self._oval(x, y, m, m, n * .36), colour))

    def _draw_chart(self) -> None:
        """The Expert chart as a drum part, one staff from start to finish."""
        c, ui, s, ink = self.chart, self.ui, self.ui.s, PALETTE["text"]
        c.delete("all")
        width, gap = max(c.winfo_width(), 10), s(GAP)
        top = s(STAFF_TOP)
        y_of = lambda step: top + round((8 - step) * gap / 2)
        thin, thick = s(1), s(5)

        def signature(x, beats, unit):
            for number, step in ((beats, 6), (unit, 2)):
                c.create_text(x, y_of(step), text=number, font=ui.font(GAP * 2.65, "bold"), fill=ink)

        # percussion clef and time signature
        for x in (10, 18):
            c.create_rectangle(s(x), y_of(6), s(x) + s(4), y_of(2), fill=ink, width=0)
        signature(s(42), *(self._midi[2][0][1:] if self._midi else (4, 4)))

        if not self._midi:
            words = c.create_text(width // 2, y_of(4), text=NO_MIDI, font=ui.font(19, "italic"), fill=ink)
            x1, _, x2, _ = c.bbox(words)
            for step in range(0, 9, 2):
                for ends in ((0, x1 - s(12)), (x2 + s(12), width)):
                    c.create_line(ends[0], y_of(step), ends[1], y_of(step), fill=ink, width=thin)
            c.configure(scrollregion=(0, 0, width, s(STAFF_H)), cursor="hand2")
            return

        res, events, sigs = self._midi
        ride = self.ride_var.get()
        notes, _ = core.to_lanes(events, core.build_map(ride))
        bars = core.bar_list(sigs, res, max(notes, default=0))[:-1] or core.bar_list(sigs, res, 0)[:1]
        beat_w, pad, left = s(BEAT_W), s(16), s(62)
        edges, room = [left], []                        # where each bar starts, and the space before its notes
        for i, bar in enumerate(bars):
            changed = i and (bar.beats, bar.unit) != (bars[i - 1].beats, bars[i - 1].unit)
            room.append(pad + (s(32) if changed else 0))
            if changed:
                signature(edges[i] + s(22), bar.beats, bar.unit)
            edges.append(edges[i] + room[i] + round(bar.length * beat_w / res))
        end = edges[-1]
        self._drawn_width = end
        for step in range(0, 9, 2):
            c.create_line(0, y_of(step), end, y_of(step), fill=ink, width=thin)

        cymbals = {core.GRN: "ride" if ride == "green" else "crash", core.BLU: "crash" if ride == "green" else "ride"}
        beat_notes: dict[tuple, list] = {}              # (bar, beat) -> [(tick, x, lowest y)]
        for tick, lanes in sorted(notes.items()):
            n = core.bar_at(bars, tick)
            inside = tick - bars[n].start
            x, ys = edges[n] + room[n] + round(inside * beat_w / res), []
            for lane, flag in lanes.items():
                cymbal = flag is not None and lane in core.CYM_FLAG
                y = y_of(STEPS[cymbals[lane]] if cymbal and lane in cymbals else STEPS[lane, cymbal])
                ys.append(y)
                if y < y_of(9):                         # the crash sits above its own little line
                    c.create_line(x - s(9), y_of(10), x + s(9), y_of(10), fill=ink, width=thin)
                c.create_image(x, y, image=self._heads[lane, cymbal])
            beat_notes.setdefault((n, inside // bars[n].pulse), []).append((tick, x, max(ys)))

        beam, stem = y_of(11) - s(24), s(5)
        for (n, beat), group in beat_notes.items():
            for _tick, x, y in group:
                c.create_line(x + stem, y - s(2), x + stem, beam, fill=ink, width=thin)
            if len(group) > 1:
                c.create_rectangle(group[0][1] + stem, beam, group[-1][1] + stem + thin, beam + s(4), fill=ink, width=0)
            bar = bars[n]
            after = [t for t, _, _ in group[1:]] + [bar.start + min(bar.length, (beat + 1) * bar.pulse)]
            short = [(nxt - t) / res < .3 for (t, _, _), nxt in zip(group, after)]
            for i, (_tick, x, _y) in enumerate(group):  # second beam for sixteenths and shorter
                if not short[i] or len(group) == 1:
                    continue
                x2 = group[i + 1][1] if i + 1 < len(group) else None
                if x2 is None and short[i - 1]:
                    continue
                x1, x2 = (x, x2) if x2 is not None else (x - s(8), x)
                c.create_rectangle(x1 + stem, beam + s(7), x2 + stem + thin, beam + s(11), fill=ink, width=0)

        played = {n for n, _ in beat_notes}
        for n in range(len(bars)):
            x = edges[n]
            if n:
                c.create_line(x, y_of(8), x, y_of(0), fill=ink, width=thin)
            c.create_text(x + (0 if n else pad), y_of(0) + s(13), text=str(n + 1), font=ui.font(13, "italic"),
                          fill=PALETTE["dim"])
            if n not in played:                         # a whole bar's rest hangs from the fourth line
                mid = (x + room[n] + edges[n + 1]) // 2
                c.create_rectangle(mid - s(7), y_of(6), mid + s(7), y_of(5), fill=ink, width=0)
        c.create_line(end - s(9), y_of(8), end - s(9), y_of(0), fill=ink, width=thin)
        c.create_rectangle(end - thick, y_of(8), end, y_of(0) + thin, fill=ink, width=0)
        c.configure(scrollregion=(0, 0, end, s(STAFF_H)), cursor="fleur" if end > width else "")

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
            res, events, _tempos, sigs = core.read_midi(path)
        except Exception as exc:  # noqa: BLE001
            self._summary = self._midi = None
            self.tempo_info.set(LEGEND)
            self._show_tempo("")
            self._set_status(f"Could not read that MIDI: {exc}", "err")
            self._draw_chart()
            return
        self._midi = (res, events, sigs)
        self.chart.xview_moveto(0)
        self._draw_chart()
        self._set_status("Check the details, then create the folder.")
        s = self._summary
        self._show_tempo(f"= {round(s['bpm'], 2):g}")
        self.tempo_info.set(f"{s['bpm']:.2f} BPM, {self._count(s['tempo_changes'] - 1, 'tempo change')}, one bar is "
                            f"{s['bar_seconds']:.3f} seconds. {LEGEND}")
        if not self.name_var.get():
            stem = Path(path).stem.replace("_", " ")
            if " - " in stem:
                artist, title = stem.split(" - ", 1)
                self.artist_var.set(artist.strip())
                self.name_var.set(title.strip())
            else:
                self.name_var.set(stem)
        self._update_shift_from_intro()

    def _show_tempo(self, text: str) -> None:
        self.bpm.configure(text=text)
        if text:
            self.tempo_mark.pack(side="left", before=self.bpm)
        else:
            self.tempo_mark.pack_forget()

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
        self.shift_var.set(str(core.intro_bars(seconds, self._summary) if seconds else 0))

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
                    line = re.sub(r"(?<=\S) {2,}", "\t", args[0])      # columns, whatever the font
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
        try:
            float(self.intro_var.get().replace(",", ".") or 0)
        except ValueError:
            return "Drums start at must be a number of seconds."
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
            if "File not found" not in error and "number" not in error and "at least" not in error:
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
            "starts_at": float(self.intro_var.get().replace(",", ".") or 0) or None,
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
                form["song_audio"], form["drums_audio"], form["art"], form["starts_at"])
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
