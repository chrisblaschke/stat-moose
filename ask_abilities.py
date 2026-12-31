"""New abilities, tried on questions frozen before the code (ask_abilities.txt).   uv run python ask_abilities.py [block]
Also rounding: every shown percentage and average of whole numbers is rounded half up from the exact makes and attempts, in the answers and on the page."""
import ast, collections, decimal, json, subprocess, sys
import ask


def fits(want, q, said=""):
    if want == "ASK":
        return q is None and said.startswith("Which ")
    if want.startswith("NO"):
        return q is None
    w = ast.literal_eval("{" + want + "}")
    if q is None:
        return False
    for k, v in w.items():
        if k[0] == "-":
            if k[1:] in q and (v == 0 or q[k[1:]] == v):
                return False
        elif k == "names":
            if [ask.nm(p) for p in q["players"]] != v:
                return False
        elif k[-1] == "_":
            if not q.get(k[:-1]):
                return False
        elif q.get(k) != v:
            return False
    return True


def rounding():
    """Every percentage up to 300 attempts and every average up to 100 games, on both sides, against exact arithmetic."""
    half = lambda a, b, n: str((decimal.Decimal(a) / decimal.Decimal(b)).quantize(decimal.Decimal(1).scaleb(-n), decimal.ROUND_HALF_UP))
    pct = [(m, a) for a in range(1, 301) for m in range(a + 1)]
    avg = [(t, g) for g in range(1, 101) for t in range(0, 40 * g, max(1, g // 8))] + [(t, g) for g in (20, 40, 80) for t in range(40 * g)]
    want = [half(100 * m, a, 1) + "%" for m, a in pct] + [half(t, g, 1) for t, g in avg]
    ours = [ask.data.dec(100 * (m / a)) + "%" for m, a in pct] + [ask.data.dec(t / g) for t, g in avg]
    line = next(z for z in open("static/app.js") if z.startswith("const R="))
    js = json.loads(subprocess.run([ask.NODE, "-e", line + "const[p,a]=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify([...p.map(([m,n])=>P1(m/n)),...a.map(([t,g])=>F1(t/g))]))"], input=json.dumps([pct, avg]), capture_output=True, text=True).stdout)
    print("rounding: answers", sum(a != b for a, b in zip(ours, want)), "wrong, page", sum(a != b for a, b in zip(js, want)), "wrong, of", len(want))


def main(only=None):
    got, block = collections.defaultdict(list), ""
    for line in open("ask_abilities.txt"):
        if line.startswith("## "):
            block = line[3:].split(":")[0].strip()
        if line.startswith("#") or not line.strip() or only and block != only:
            continue
        text, want = line.strip().split(" => ")
        r = ask.guarded(text=text)
        q = r.get("query") if r["ok"] else None
        ok = "error" not in r and any(fits(w, q, r["sentence"]) for w in want.split("|"))
        got[block].append(ok)
        if not ok:
            print(f"MISS [{block}] {text}\n     wanted {want}\n     got {q if q else r['sentence']}")
        elif only:
            print("ok  ", text, "\n      ", r["sentence"][:300])
    for b, z in got.items():
        print(f"{b}: {sum(z)} of {len(z)}")
    print("all:", sum(map(sum, got.values())), "of", sum(map(len, got.values())))


if __name__ == "__main__":
    ask.S.load()
    main(*sys.argv[1:])
    rounding()
