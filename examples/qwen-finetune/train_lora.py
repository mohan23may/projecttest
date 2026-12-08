"""Fine-tune a Qwen model with LoRA on a chat dataset (JSONL), on your own machine.

    python train_lora.py                                   # Qwen2.5-0.5B-Instruct, support-chats.jsonl, 3 epochs
    python train_lora.py --model Qwen/Qwen2.5-1.5B-Instruct --epochs 2

Runs on an NVIDIA GPU (CUDA), an Apple Silicon Mac (MPS) or the CPU, picked automatically. The model is downloaded
from Hugging Face the first time (about 1 GB for the 0.5B model) and cached in ~/.cache/huggingface.

Dataset: one JSON object per line, in any of three formats (they can be mixed):
  {"messages": [{"role": "system"|"user"|"assistant", "content": "..."}]}   chat; only the assistant's reply is trained
  {"prompt": "...", "completion": "..."}                                     only the completion is trained
  {"text": "..."}                                                            plain text, all of it is trained: the model
                                                                             learns the content and style of documents
The first two are the formats the console accepts (POST /v1/datasets). prepare_folder.py turns a folder of documents
into the third.

Output (in --out, default ./output):
  adapter/        the LoRA adapter (adapter_config.json, adapter_model.safetensors): load it with PEFT, or serve it
                  with vLLM: vllm serve <model> --enable-lora --lora-modules support=./output/adapter
  metrics.json    loss per epoch, settings, time taken
  answers.json    the held-out questions answered before and after training
"""
import argparse
import json
import math
import random
import time
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = Path(__file__).parent


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct", help="Hugging Face model id or a local folder")
    ap.add_argument("--data", default=str(HERE / "support-chats.jsonl"))
    ap.add_argument("--questions", default=str(HERE / "test-questions.json"), help="held-out questions to compare")
    ap.add_argument("--out", default="output")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--lora-r", type=int, default=16, help="LoRA rank (adapter size)")
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--max-length", type=int, default=512, help="tokens per example; longer ones are cut")
    ap.add_argument("--max-steps", type=int, default=0, help="stop after this many steps (0: run all epochs)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "mps", "cpu"])
    return ap.parse_args()


def pick_device(choice: str) -> str:
    if choice != "auto":
        return choice
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def load_rows(path: str) -> list:
    """Each row is a chat (a list of messages) or a plain text (a str)."""
    rows = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        if isinstance(r.get("text"), str):
            rows.append(r["text"])
            continue
        if "messages" in r:
            msgs = r["messages"]
        elif "prompt" in r and "completion" in r:
            msgs = [{"role": "user", "content": r["prompt"]}, {"role": "assistant", "content": r["completion"]}]
        else:
            raise SystemExit(f"{path} line {n}: expected `messages`, `prompt` and `completion`, or `text`")
        if msgs[-1]["role"] != "assistant":
            raise SystemExit(f"{path} line {n}: the last message must be the assistant's reply")
        rows.append(msgs)
    if not rows:
        raise SystemExit(f"{path} has no examples")
    return rows


def encode(tok, msgs, max_length: int) -> dict:
    """Token ids for the whole chat; labels are -100 (ignored) everywhere except the assistant's reply.
    For plain text, every token is a label."""
    if isinstance(msgs, str):
        ids = tok(msgs + (tok.eos_token or ""), add_special_tokens=False)["input_ids"][:max_length]
        return {"input_ids": ids, "labels": list(ids)}
    prefix = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
    full = tok.apply_chat_template(msgs, tokenize=False)
    prefix_ids = tok(prefix, add_special_tokens=False)["input_ids"]
    ids = tok(full, add_special_tokens=False)["input_ids"][:max_length]
    labels = [-100] * min(len(prefix_ids), len(ids)) + ids[len(prefix_ids):]
    return {"input_ids": ids, "labels": labels[:len(ids)]}


def batches(examples: list[dict], size: int, pad_id: int, shuffle: bool):
    order = list(range(len(examples)))
    if shuffle:
        random.shuffle(order)
    for i in range(0, len(order), size):
        chunk = [examples[j] for j in order[i:i + size]]
        width = max(len(e["input_ids"]) for e in chunk)
        ids = torch.full((len(chunk), width), pad_id)
        labels = torch.full((len(chunk), width), -100)
        mask = torch.zeros((len(chunk), width), dtype=torch.long)
        for k, e in enumerate(chunk):
            n = len(e["input_ids"])
            ids[k, :n] = torch.tensor(e["input_ids"])
            labels[k, :n] = torch.tensor(e["labels"])
            mask[k, :n] = 1
        yield ids, labels, mask


@torch.no_grad()
def answer(model, tok, system: str, questions: list[str], device: str) -> list[str]:
    model.eval()
    out = []
    for q in questions:
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": q}]
        prompt = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        ids = tok(prompt, return_tensors="pt").to(device)
        gen = model.generate(**ids, max_new_tokens=80, do_sample=False, pad_token_id=tok.pad_token_id)
        out.append(tok.decode(gen[0, ids["input_ids"].shape[1]:], skip_special_tokens=True).strip())
    return out


def main():
    args = parse_args()
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = pick_device(args.device)
    dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float32
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    print(f"device {device}, dtype {str(dtype).replace('torch.', '')}, model {args.model}")

    tok = AutoTokenizer.from_pretrained(args.model)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=dtype).to(device)

    rows = load_rows(args.data)
    examples = [encode(tok, m, args.max_length) for m in rows]
    print(f"{len(examples)} examples from {args.data}")
    held = json.loads(Path(args.questions).read_text()) if Path(args.questions).exists() else {"system": "", "questions": []}
    before = answer(model, tok, held["system"], held["questions"], device)

    model = get_peft_model(model, LoraConfig(r=args.lora_r, lora_alpha=args.lora_alpha, lora_dropout=0.05, task_type="CAUSAL_LM",
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj"]))
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print(f"training {trainable:,} of {total:,} parameters ({100 * trainable / total:.2f}%)")

    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr)
    steps_per_epoch = math.ceil(len(examples) / args.batch_size)
    total_steps = steps_per_epoch * args.epochs if not args.max_steps else min(args.max_steps, steps_per_epoch * args.epochs)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: max(0.0, 1 - s / max(1, total_steps)))
    history, step, t0 = [], 0, time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        losses = []
        for ids, labels, mask in batches(examples, args.batch_size, tok.pad_token_id, shuffle=True):
            loss = model(input_ids=ids.to(device), attention_mask=mask.to(device), labels=labels.to(device)).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
            step += 1
            losses.append(loss.item())
            print(f"epoch {epoch} step {step}/{total_steps} loss {loss.item():.4f}", flush=True)
            if step >= total_steps:
                break
        history.append({"epoch": epoch, "mean_loss": round(sum(losses) / len(losses), 4)})
        print(f"epoch {epoch} mean loss {history[-1]['mean_loss']}")
        if step >= total_steps:
            break

    model.save_pretrained(out / "adapter")
    tok.save_pretrained(out / "adapter")
    after = answer(model, tok, held["system"], held["questions"], device)
    seconds = round(time.time() - t0, 1)
    (out / "metrics.json").write_text(json.dumps({
        "model": args.model, "dataset": args.data, "examples": len(examples), "device": device, "epochs": args.epochs,
        "steps": step, "learning_rate": args.lr, "batch_size": args.batch_size, "lora_r": args.lora_r,
        "lora_alpha": args.lora_alpha, "trainable_parameters": trainable, "loss_by_epoch": history,
        "training_seconds": seconds}, indent=2))
    (out / "answers.json").write_text(json.dumps([{"question": q, "before": b, "after": a}
                                                  for q, b, a in zip(held["questions"], before, after)], indent=2))
    print(f"\ndone in {seconds}s. adapter: {out / 'adapter'}")
    for q, b, a in zip(held["questions"], before, after):
        print(f"\nQ: {q}\n  before: {b}\n  after:  {a}")


if __name__ == "__main__":
    main()
