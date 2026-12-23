# <img src="assets/logo.png" width="40" align="top" alt=""> Chartbeat

*Built December 2026*

Turns a drum MIDI into a ready-to-play **Clone Hero Pro Drums** song folder:
`notes.chart`, `song.ini`, and optionally the song audio, a drum stem and album art.

Got drum sheet music instead of a MIDI? Export a MIDI from MuseScore, Guitar Pro,
Sibelius or Finale first. It's usually one menu option.

![The window is a page of drum sheet music: title in the middle, tempo on the left, artist on the right, and the drum part with colored noteheads](assets/screenshot.png)

## What it does

- **Shows the chart before you create it.** The window is a page of sheet music. Pick a MIDI and the
  Expert chart appears as a drum part you can scroll: crosses are cymbals, round notes are drums,
  and each notehead has the color of the pad you hit. Write the title and artist straight onto the page.
- **Maps General MIDI drums to Pro Drums.** The snare goes to red, the hi-hat to
  the yellow cymbal, toms to yellow, blue and green, and ride and crash to green and blue (switchable).
- **Builds all four difficulties.** Hard, Medium and Easy are made by snapping to a
  coarser grid, thinning fast kick/snare runs, and dropping hi-hats stacked on snares.
- **Adds drum fills and star power.** About one fill every 4 bars (roughly Harmonix
  density), only where the next bar has a note to land on, plus star power phrases.
- **Follows the time signature.** 6/8, 7/8 and songs that change partway keep the right bars, both in the
  preview and in the chart.
- **Handles intros the safe way.** Type when the first drum is heard in the audio. The chart moves by
  whole bars, and the silent bars get their own tempo so that drum lands on that exact moment.
  It never writes the deprecated `delay` tag or `song_length`.
- **Validates before writing.** Every block must have ascending ticks; a single
  out-of-order line makes Clone Hero silently drop the song. If validation
  fails, nothing is written.
- **Converts audio.** `.ogg` is copied; mp3/wav/flac are converted to `.ogg` if
  [ffmpeg](https://ffmpeg.org) is installed.

## Using it

1. Pick the drum MIDI. The title and artist are filled from a `Artist - Title.mid` file name.
2. Check the song details and your charter name (remembered next time).
3. Enter when the first drum is heard in the audio (in seconds). The bars to add are worked out for you.
4. Optionally pick the song audio, a drum stem and album art.
5. Pick your Clone Hero `Songs` folder once, then **Create song folder**.
6. In Clone Hero, rescan songs.

## Download

Get `Chartbeat.exe` from the [Releases page](https://github.com/Nagy354/chartbeat/releases).
It's one file with nothing to install. Windows may warn about an unknown publisher because
the file isn't signed: choose **More info**, then **Run anyway**.

GitHub Actions tests and builds it on Windows on every push.

Or build it yourself on Windows with `build_exe.bat`, or run from source:

```
pip install mido
python chartbeat_gui.py
```

## Command line

```
python chartbeat_core.py song.mid --out "Songs/Artist - Title" \
    --name "Title" --artist "Artist" --charter "Nagy" --ride green --starts-at 20.571 \
    --song-audio song.mp3 --drums-audio drums.wav --album-art cover.png
```

## Notes

- The chart uses a single kick pedal (no 2x kick).
- MIDI notes outside the General MIDI drum map (claps, cowbell, etc.) are skipped and listed as a warning.
- After converting stems with UVR5, don't leave `.wav` files in the song folder.
  The game loads them alongside the `.ogg` files. Chartbeat warns if it finds any.
