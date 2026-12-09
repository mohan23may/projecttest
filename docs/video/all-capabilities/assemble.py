# python3 assemble.py <out.mp4> <chapter> <chapter> ...: join chapter videos (stream copy) and voice tracks, then a
# two-pass linear loudnorm to -16 LUFS / -1.5 dBTP, AAC 192 kbit/s at 48 kHz. Writes <out>.chapters.json with times.
import json, re, subprocess, sys
out, chs = sys.argv[1], sys.argv[2:]
open("chapters/list.txt", "w").write("".join(f"file '{c}.mp4'\n" for c in chs))
r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-f", "concat", "-safe", "0", "-i", "chapters/list.txt", "-c", "copy", "chapters/joined.mp4"], capture_output=True, text=True)
assert r.returncode == 0, r.stderr[-1500:]
inputs = sum([["-i", f"chapters/{c}.wav"] for c in chs], [])
LIM = ",alimiter=limit=0.32:attack=5:release=60:level=false:asc=1"   # speech peaks down to about -10 dBFS so loudnorm can stay linear
cat = "".join(f"[{i}:a]" for i in range(len(chs))) + f"concat=n={len(chs)}:v=0:a=1" + LIM
def run(extra, outargs):
    return subprocess.run(["ffmpeg", "-y", "-hide_banner", *inputs, "-filter_complex", cat + extra + "[aout]", *outargs], capture_output=True, text=True)
r = run(",loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", ["-map", "[aout]", "-f", "null", "-"])
m = json.loads(re.findall(r"\{[^{}]*\}", r.stderr)[-1])
ln = (f",loudnorm=I=-16:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
      f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true:print_format=json,aresample=48000")
r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-i", "chapters/joined.mp4", *sum([["-i", f"chapters/{c}.wav"] for c in chs], []), "-filter_complex",
    "".join(f"[{i+1}:a]" for i in range(len(chs))) + f"concat=n={len(chs)}:v=0:a=1" + LIM + ln + "[aout]",
    "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest", "-movflags", "+faststart", out], capture_output=True, text=True)
assert r.returncode == 0, r.stderr[-1500:]
m2 = json.loads(re.findall(r"\{[^{}]*\}", r.stderr)[-1]); print("pass 2", m2["normalization_type"], m2["output_i"], m2["output_tp"])
t, times = 0.0, []
for c in chs:
    j = json.load(open(f"chapters/{c}.json"))
    times.append({"chapter": c, "start": t, "scenes": [{**s, "at": s["at"] + t} for s in j["scenes"]], "presses": [{**p, "t": p["t"] + t} for p in j["presses"]]})
    t += j["duration"]
json.dump({"duration": t, "measured": m, "pass2": m2, "chapters": times}, open(out + ".chapters.json", "w"), indent=1)
print("duration", t, "measured", m["input_i"], m["input_tp"])
