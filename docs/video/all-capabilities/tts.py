import json, re, subprocess, sys
REP = [(r"ORD-2026-0117", "O R D, twenty twenty-six, oh one one seven"), (r"au-syd-1", "A U Sydney 1"), (r"admin@harbourbank\.test", "admin at harbour bank dot test"), (r"\bmy-lab\b", "my lab"), (r"8,431\.50 dollars", "8,431 dollars 50"), (r"8,431\.50", "8,431 dollars 50"), (r"6,263\.40", "6,263 dollars 40"), (r"risk-features-2026q3", "risk features, twenty twenty-six Q3"), (r"risk-models", "risk models"), (r"risk-batch", "risk batch"), (r"analyst-notebook", "analyst notebook"), (r"risk-train", "risk train"), (r"\bXid\b", "X I D"), (r"\bH200s\b", "H two hundreds"), (r"\bVAST\b", "Vast"), (r"\bURI\b", "U R I"), (r"\bAlt\b", "Alt"), (r"\bid\b", "I D"), (r"On-demand", "On demand"), (r"on-demand", "on demand"),(r"\bQLoRA\b", "Q Lora"), (r"\bLoRA\b", "Lora"), (r"\bH200\b", "H two hundred"), (r"\bH100\b", "H one hundred"),
 (r"vllm-endpoint", "V L L M endpoint"), (r"\bv0\.35\.0\b", "version zero point thirty-five"), (r"\bversion 0\.3\.0\b", "version zero point three"),
 (r"\bvLLM\b", "V L L M"), (r"\bllm-d\b", "L L M D"), (r"\bKueue\b", "Kyoo"), (r"\bNIM\b", "Nim"), (r"\bNeMo\b", "Nemo"), (r"\bNVIDIA\b", "Nvidia"),
 (r"\bQwen 2\.5 7B\b", "Kwen two point five, seven B"), (r"\bQwen\b", "Kwen"), (r"\bLlama 3\.1 405B\b", "Llama three point one, four oh five B"),
 (r"\bBF16\b", "B F sixteen"), (r"\bEAGLE-3\b", "Eagle three"), (r"\bn-gram\b", "N-gram"), (r"\bKServe\b", "K Serve"), (r"\bKEDA\b", "Keda"),
 (r"\bRDMA\b", "R D M A"), (r"\bSGLang\b", "S G Lang"), (r"\bvCluster\b", "V Cluster"), (r"\bOpenTofu\b", "Open Tofu"), (r"\bGitOps\b", "Git Ops"),
 (r"oauth2-proxy", "O auth two proxy"), (r"\bPKCE\b", "pixie"), (r"\bCSRF\b", "C S R F"), (r"\bCORS\b", "cores"), (r"\bHttpOnly\b", "H T T P only"),
 (r"\bSCIM\b", "skim"), (r"\bMFA\b", "M F A"), (r"\bDCGM\b", "D C G M"), (r"\bMFU\b", "M F U"), (r"\bS3\b", "S three"), (r"\bSKUs\b", "S K Us"), (r"\bSKU\b", "S K U"),
 (r"\bAPI's\b", "A P I's"), (r"\bAPI\b", "A P I"), (r"\bPII\b", "P I I"), (r"\bLLM\b", "L L M"), (r"\bArgo CD\b", "Argo C D"), (r"\bGPU-hours\b", "GPU hours"),
 (r"\bAI\b", "A I"), (r"support-qwen", "support Kwen"), (r"platform-lab", "platform lab"), (r"\bMeteringAdapter\b", "metering adapter"), (r"\bBillingAdapter\b", "billing adapter"),
 (r"\bZarf\b", "Zarf"), (r"\bSlinky\b", "Slinky"), (r"\bDPO\b", "D P O"), (r"\bp50\b", "P fifty"), (r"\bp95\b", "P ninety-five")]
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
