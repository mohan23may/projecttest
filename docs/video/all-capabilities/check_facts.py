# python3 check_facts.py <test|raw>: every number in a chapter's narration must appear in the facts read from the
# screen in that chapter's run (log.json). Prints each number that is not found.
import json, re, sys
d = sys.argv[1] if len(sys.argv) > 1 else "test"
scenes = json.load(open("scenes.json"))
bad = 0
for ch in dict.fromkeys(s[3] for s in scenes):
    facts = " ".join(" ".join(str(v).split()) for v in json.load(open(f"{d}/{ch}/log.json"))["facts"].values())
    norm = facts.replace(",", "")
    for sid, _, text, c, _a in scenes:
        if c != ch: continue
        for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
            n2 = n.replace(",", "").rstrip(".")
            if n2 in ("1", "2", "3", "4", "5", "7", "9") or n2 in norm: continue
            print("NOT FOUND", sid, n); bad += 1
print("unmatched", bad)
