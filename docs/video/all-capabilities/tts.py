import json, re, subprocess, sys
REP = [(r"acme-train-2", "acme train 2"), (r"acme-train", "acme train"), (r"acme-sft", "acme S F T"), (r"acme-llm", "acme L L M"), (r"acme-chat", "acme chat"),
 (r"acme-code", "acme code"), (r"acme-app", "acme app"), (r"route/acme", "route slash acme"), (r"ddp-run", "D D P run"), (r"risk-train", "risk train"),
 (r"gpu-pool", "GPU pool"), (r"\bKueue\b", "Kyoo"), (r"\bvLLM\b", "V L L M"), (r"\bDCGM's\b", "D C G M's"), (r"\bDCGM\b", "D C G M"), (r"\bSM-active\b", "S M active"), (r"\bSM\b", "S M"),
 (r"\bTrainJob\b", "Train Job"), (r"\bLLMOps\b", "L L M ops"), (r"\bXid\b", "X I D"), (r"\bAPI\b", "A P I"), (r"\bH100\b", "H 100"), (r"\bH200\b", "H 200"), (r"\bB200\b", "B 200"),
 (r"\b14\.2K\b", "14.2 thousand"), (r"\b11\.6K\b", "11.6 thousand"), (r"\b12\.1K\b", "12.1 thousand"), (r"\bUSD ([\d,.]+)", r"\1 US dollars"), (r"\$([\d,.]+)", r"\1 dollars"),
 (r"ORD-2026-0117", "O R D, twenty twenty-six, oh one one seven"), (r"au-syd-1", "A U Sydney 1"), (r"admin@harbourbank\.test", "admin at harbour bank dot test"),
 (r"\bmy-lab\b", "my lab"), (r"platform-lab", "platform lab"), (r"risk-models", "risk models"), (r"support-assistant-lora", "support assistant Lora"),
 (r"support-assistant", "support assistant"), (r"support-chat", "support chat"), (r"support-sft-v2", "support S F T v2"), (r"support-70b-qlora", "support 70 B, Q Lora"),
 (r"support-tone-dpo", "support tone D P O"), (r"code-assist", "code assist"), (r"code-optimised", "code optimised"), (r"chat-small", "chat small"),
 (r"train-pool", "train pool"), (r"ddp-pretrain", "D D P pretrain"), (r"\bQLoRA\b", "Q Lora"), (r"\bLoRA\b", "Lora"), (r"\bMFU\b", "M F U"),
 (r"\bFLOPs\b", "flops"), (r"\bBF16\b", "B F sixteen"), (r"\bFP8\b", "F P eight"), (r"\bKV\b", "K V"), (r"\bBIOS\b", "bios"), (r"\bp50\b", "P fifty"),
 (r"\bGPU-hours\b", "GPU hours"), (r"\bGPU-hour\b", "GPU hour"), (r"\bn-gram\b", "N-gram"), (r"\bv2\b", "v 2"), (r"\bGB\b", "gigabytes"), (r"\bAI\b", "A I"), (r"\bML\b", "M L")]
import numpy as np, wave
from piper import PiperVoice
from piper.config import SynthesisConfig
import os as _os
voice = PiperVoice.load(_os.environ.get("PIPER_VOICE", "voices/en_US-lessac-high.onnx"))
cfg = SynthesisConfig(normalize_audio=False, noise_scale=0.55, length_scale=1.0)
import hashlib, os
scenes = json.load(open("scenes.json"))
only = set(sys.argv[1:])
os.makedirs("audio", exist_ok=True)
durs = json.load(open("durations.json")) if os.path.exists("durations.json") else {}
cache = json.load(open("audio/cache.json")) if os.path.exists("audio/cache.json") else {}
for sid, _, text, ch, *_r in scenes:
    if only and ch not in only: continue
    h = hashlib.sha1(text.encode()).hexdigest()
    if cache.get(sid) == h and os.path.exists(f"audio/{sid}.wav"): continue
    t = text
    for a, b in REP: t = re.sub(a, b, t)
    parts, rate = [], voice.config.sample_rate
    gap = np.zeros(int(0.25 * rate), dtype=np.float32)
    for ch in voice.synthesize(t, cfg):
        parts += [ch.audio_float_array.astype(np.float32), gap]
    audio = np.concatenate(parts[:-1])
    audio = audio * (0.5 / max(np.max(np.abs(audio)), 1e-6))   # one gain for the whole clip, peak at -6 dBFS
    with wave.open(f"audio/{sid}.wav", "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    durs[sid] = len(audio) / rate
    cache[sid] = h
    json.dump(durs, open("durations.json", "w"), indent=1); json.dump(cache, open("audio/cache.json", "w"))
print(len(durs), "clips", round(sum(durs.values()),1), "s")
