# python3 mux_ch.py <chapter>: one chapter's video (H.264, CRF 28, 25 fps, no audio) and its voice track
# (48 kHz float WAV: soxr resampling, 70 Hz high-pass, no clip sped up more than 4%), not yet loudness-normalised.
import json, glob, subprocess, sys
ch = sys.argv[1]
L = json.load(open(f"raw/{ch}/log.json")); log = L["log"]
durs = json.load(open("durations.json"))
off = log[0]["start"] - 0.3
D = round((L["end"] - off) * 25) / 25
vid = glob.glob(f"raw/{ch}/*.webm")[0]
r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-ss", f"{off:.3f}", "-i", vid, "-vf", f"fps=25,tpad=stop_mode=clone:stop_duration=2,format=yuv420p",
    "-frames:v", str(int(round(D * 25))), "-c:v", "libx264", "-preset", "slow", "-crf", "28", "-an", f"chapters/{ch}.mp4"], capture_output=True, text=True)
assert r.returncode == 0, r.stderr[-1500:]
inputs, filt, info = [], [], []
for i, s in enumerate(log):
    inputs += ["-i", f"audio/{s['sid']}.wav"]
    nxt = log[i + 1]["start"] if i + 1 < len(log) else (L["end"] - 0.3)
    slot = nxt - s["start"] - 0.2
    tempo = max(1.0, durs[s["sid"]] / slot)
    assert tempo <= 1.04, (s["sid"], tempo)
    d = int(round((s["start"] - off) * 1000)) + 150
    t = f",atempo={tempo:.4f}" if tempo > 1 else ""
    filt.append(f"[{i}:a]aresample=48000:resampler=soxr,highpass=f=70,lowpass=f=11000{t},adelay={d}|{d}[a{i}]")
    info.append({"sid": s["sid"], "title": s["title"], "at": s["start"] - off + 0.15, "tempo": round(tempo, 4), "dur": durs[s["sid"]]})
mix = "".join(f"[a{i}]" for i in range(len(log))) + f"amix=inputs={len(log)}:normalize=0:dropout_transition=0,apad,atrim=0:{D:.3f}[aout]"
r = subprocess.run(["ffmpeg", "-y", "-hide_banner", *inputs, "-filter_complex", ";".join(filt + [mix]), "-map", "[aout]", "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "1", f"chapters/{ch}.wav"], capture_output=True, text=True)
assert r.returncode == 0, r.stderr[-1500:]
presses = [{"t": p["t"] - off, "what": p["what"]} for p in L["presses"]]
json.dump({"chapter": ch, "duration": D, "scenes": info, "presses": presses}, open(f"chapters/{ch}.json", "w"), indent=1)
print(ch, "duration", D, "max tempo", max(x["tempo"] for x in info))
