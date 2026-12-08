"""Ask the fine-tuned model a question: the base model with the LoRA adapter from train_lora.py.

    python chat.py "How do I order a replacement card?"
    python chat.py --no-adapter "How do I order a replacement card?"     # the base model, for comparison
"""
import argparse
import json
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = Path(__file__).parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--adapter", default="output/adapter")
    ap.add_argument("--no-adapter", action="store_true")
    args = ap.parse_args()
    device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForCausalLM.from_pretrained(args.model).to(device)
    if not args.no_adapter:
        model = PeftModel.from_pretrained(model, args.adapter).to(device)
    system = json.loads((HERE / "test-questions.json").read_text())["system"]
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": args.question}]
    ids = tok(tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True), return_tensors="pt").to(device)
    with torch.no_grad():
        gen = model.generate(**ids, max_new_tokens=120, do_sample=False, pad_token_id=tok.eos_token_id)
    print(tok.decode(gen[0, ids["input_ids"].shape[1]:], skip_special_tokens=True).strip())


if __name__ == "__main__":
    main()
