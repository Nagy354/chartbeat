"""Build a small synthetic General MIDI drum file for tests."""
import mido

def make(path, bpm=140, bars=16, res=480):
    mf = mido.MidiFile(ticks_per_beat=res)
    tr = mido.MidiTrack(); mf.tracks.append(tr)
    tr.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    tr.append(mido.MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    events = []  # (tick, note)
    bar = res * 4
    for b in range(bars):
        base = b * bar
        events += [(base, 36), (base + 2 * res, 36)]                 # kick 1 & 3
        events += [(base + res, 38), (base + 3 * res, 38)]           # snare 2 & 4
        cym = 51 if b >= bars // 2 else 42                           # ride 2nd half, hats 1st
        events += [(base + i * res // 2, cym) for i in range(8)]     # eighths
        if b % 4 == 0:
            events.append((base, 49))                                # crash on bar start
        if b % 4 == 3:
            events += [(base + 3 * res + i * res // 4, n)             # tom fill on beat 4
                       for i, n in enumerate((48, 45, 43, 41))]
    events.append((0, 39))                                           # hand clap: unmapped
    events.sort()
    t = 0
    for tick, note in events:
        tr.append(mido.Message("note_on", channel=9, note=note, velocity=100, time=tick - t))
        tr.append(mido.Message("note_off", channel=9, note=note, velocity=0, time=0))
        t = tick
    mf.save(path)


def make_grid(path, signatures, res=480, bpm=120):
    """A kick on beat one of every bar and hi-hats on every eighth. `signatures` lists
    (beats, unit, bars). Returns the tick where each bar starts."""
    mf = mido.MidiFile(ticks_per_beat=res)
    tr = mido.MidiTrack(); mf.tracks.append(tr)
    tr.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    events, starts, t = [], [], 0
    for beats, unit, bars in signatures:
        events.append((t, mido.MetaMessage("time_signature", numerator=beats, denominator=unit)))
        for _ in range(bars):
            starts.append(t)
            length = res * 4 * beats // unit
            events += [(t, mido.Message("note_on", channel=9, note=36, velocity=100))]
            events += [(t + i, mido.Message("note_on", channel=9, note=42, velocity=100)) for i in range(0, length, res // 2)]
            t += length
    last = 0
    for tick, message in sorted(events, key=lambda e: (e[0], e[1].type != "time_signature")):
        tr.append(message.copy(time=tick - last))
        last = tick
    mf.save(path)
    return starts
