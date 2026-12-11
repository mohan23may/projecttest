# python3 check_screen.py <raw|test> [chapter ...]
# For every scene, checks that each name, number and label in its caption and narration was on the screen while the
# scene ran (the text rec.cjs sampled every half second, overlays left out; for a card scene, the card).
# Prints every term it cannot find; an empty list means the scene passed.
import json, re, sys, os
base = sys.argv[1]
only = set(sys.argv[2:])
scenes = json.load(open("scenes.json"))
META = json.load(open("chapters.json"))
# Words that are ordinary English or the film's own framing, not names or labels taken from the screen.
COMMON = set("""a an and the of to in on for with by at as is it its it's are be from or no not this that these those we our
us you your one per each every all any more most less then now so but too also into out up down over under only same
new own here there which who what when where why how than off next last first second it a their them they here""".split())
FRAME = {"Outcome", "Objective", "Chapter", "Signed", "Back", "Here", "For", "The", "A", "An", "In", "On", "It", "Its",
         "And", "As", "We", "Our", "To", "Not", "One", "Only", "Every", "Each", "With", "Over", "Over", "Training",
         "Traffic", "Everyone", "This", "Run", "Create", "Cost", "Sizing", "Evaluation", "Usage", "Outcome:"}
# Stated outside the screen on purpose, and listed in the report: the mock-adapter note and Keycloak.
EXEMPT = {"goal-tiers": {"mock", "adapters"}, "roles-stepup": {"Keycloak", "production"}}
WORDNUM = {"one": "1", "two": "2", "three": "3", "four": "4", "eight": "8"}

def norm(t):
    return re.sub(r"\s+", " ", t.replace(" ", " ")).lower()

def terms(text):
    out = []
    # numbers, as written (1,007; 51.8; 2026; 0.4476)
    out += re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    # identifiers: anything with a hyphen, dot, slash, @ or digit inside a word
    out += [w for w in re.findall(r"[A-Za-z][\w.@/×-]*[\w]", text) if re.search(r"[-./@]|\d", w) and not re.fullmatch(r"[\d.,]+", w)]
    # capitalised words that are not the first word of a sentence
    for sent in re.split(r"(?<=[.:;!?])\s+", text):
        ws = re.findall(r"[A-Za-z][\w'’-]*", sent)
        for w in ws[1:]:
            if w[0].isupper() and w not in FRAME:
                out.append(w)
    return out

log = {}
for ch in sorted(os.listdir(base)):
    if only and ch not in only: continue
    p = f"{base}/{ch}/log.json"
    if os.path.exists(p):
        for e in json.load(open(p))["log"]:
            log[e["sid"]] = e.get("screen", "")
bad = 0
for sid, cap, nar, ch, act in scenes:
    if only and ch not in only: continue
    if sid not in log: print(f"{sid}: not recorded"); continue
    scr = log[sid]
    if act != "card":   # the card can still be fading out as a scene starts: it does not count for that scene
        m = META[ch]
        for t in [m.get("objective", ""), m.get("outcome", ""), f"Chapter {m['n']} · {m['title']}", "OBJECTIVE", "OUTCOME"]:
            if t: scr = scr.replace(t, "")
    scr = norm(scr)
    scr_nocomma = scr.replace(",", "")
    miss = []
    for t in terms(cap + ". " + nar):
        if t in EXEMPT.get(sid, ()): continue
        tl = t.lower().rstrip(".,")
        if tl.endswith("'s") or tl.endswith("’s"): tl = tl[:-2]
        if tl in scr or tl.replace(",", "") in scr_nocomma: continue
        miss.append(t)
    if miss:
        bad += 1
        print(f"{sid}: {sorted(set(miss))}")
print(f"{bad} scene(s) with terms not found on screen")
