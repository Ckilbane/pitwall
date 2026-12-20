"""Playoff finish vs expectation for FMA alliances, 2023-2026.

Usage: python3 -I outcomes.py DATA_DIR OUT_DIR
Finish comes from the 8-alliance double-elimination bracket. Expected finish comes from a linear model on
seed and the pre-elim EPA of the captain and first pick. The gap is credited to the rest of the alliance
(the second pick, plus DCMP third picks, strategy and luck).
"""
import glob, gzip, json, os, sys
import numpy as np, pandas as pd

DATA, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
# losing these double-elim sets ends an alliance's run, at this place
ELIM_PLACE = {5: 7, 6: 7, 9: 5, 10: 5, 12: 4, 13: 3}

def cols(block):
    c = block["cols"]
    return [dict(zip(c, row)) for row in zip(*c.values())]

rows = []
for y in (2023, 2024, 2025, 2026):
    for f in sorted(glob.glob(f"{DATA}/published/{y}/events/*.json.gz")):
        with gzip.open(f, "rt") as fh:
            d = json.load(fh)
        m = d["meta"]
        if m["district"] != "fma" or not d["alliances"]:
            continue
        te = cols(d["team_events"])
        epa = dict(zip(d["team_events"]["cols"]["team"], d["team_events"]["models"]["epa"]["epa_pre_elim"]))
        played = [r["team"] for r in te if (r["qual_count"] or 0) > 0]
        vals = np.array([epa[t] for t in played], float)
        mu, sd = vals.mean(), vals.std(ddof=1)
        z = lambda t: (epa[t] - mu) / sd if t in epa and epa[t] is not None else np.nan
        matches = [x for x in cols(d["matches"]) if x["comp_level"] in ("sf", "f") and x["winner"] in ("red", "blue")]
        matches.sort(key=lambda x: x["seq"])
        sets = {(x["comp_level"], x["set_number"]) for x in matches}
        if len(sets) < 14:
            print("skip (bracket)", m["key"], len(sets), file=sys.stderr); continue
        for k, a in enumerate(d["alliances"]):
            members = set(a["picks"]) | ({a["backup"]["in"]} if isinstance(a.get("backup"), dict) and a["backup"].get("in") else set())
            place = None
            if (a.get("status") or {}).get("status") == "won":
                place = 1
            else:
                for x in matches:
                    side = "red" if members & set(x["red"]) else "blue" if members & set(x["blue"]) else None
                    if side is None or x["winner"] == side:
                        continue
                    if x["comp_level"] == "f":
                        place = 2
                    elif x["set_number"] in ELIM_PLACE:
                        place = ELIM_PLACE[x["set_number"]]
            if place is None:
                print("no place", m["key"], k + 1, file=sys.stderr); continue
            p = a["picks"]
            rows.append(dict(year=y, event=m["key"], event_type=m["type"], seed=k + 1, captain=p[0], first_pick=p[1],
                             second_pick=p[2] if len(p) > 2 else None, place=place,
                             cap_z=z(p[0]), p1_z=z(p[1]), p2_z=z(p[2]) if len(p) > 2 else np.nan))

df = pd.DataFrame(rows)

def ols(X, y):
    X = np.column_stack([np.ones(len(X)), X]); b, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ b; r2 = 1 - resid.var() / y.var()
    se = np.sqrt(np.diag(resid.var() * np.linalg.inv(X.T @ X)))
    return b, se, r2

ok = df.dropna(subset=["cap_z", "p1_z", "p2_z"]).copy()
y = ok.place.to_numpy(float)
b0, se0, r20 = ols(ok[["seed", "cap_z", "p1_z"]].to_numpy(), y)
b1, se1, r21 = ols(ok[["seed", "cap_z", "p1_z", "p2_z"]].to_numpy(), y)
ok["expected"] = np.column_stack([np.ones(len(ok)), ok[["seed", "cap_z", "p1_z"]].to_numpy()]) @ b0
ok["beat_by"] = ok.expected - ok.place          # positive = finished better than the top two robots and seed predicted

model = {"n_alliances": int(len(ok)), "r2_without_p2": float(r20), "r2_with_p2": float(r21),
         "coef_with_p2": dict(zip(["const", "seed", "cap_z", "p1_z", "p2_z"], map(float, b1))),
         "se_with_p2": dict(zip(["const", "seed", "cap_z", "p1_z", "p2_z"], map(float, se1)))}
cap = ok.groupby("captain").agg(alliances=("place", "size"), avg_place=("place", "mean"), avg_expected=("expected", "mean"),
                                beat_by=("beat_by", "mean"), p2_z=("p2_z", "mean"), wins=("place", lambda s: int((s == 1).sum())))
cap = cap[cap.alliances >= 3].sort_values("beat_by", ascending=False)
sp = ok.groupby("second_pick").agg(times_picked=("place", "size"), beat_by=("beat_by", "mean"), avg_place=("place", "mean"))
sp = sp[sp.times_picked >= 3].sort_values("beat_by", ascending=False)
ok.to_csv(f"{OUT}/alliances.csv", index=False)
cap.to_csv(f"{OUT}/captain_outcomes.csv")
sp.to_csv(f"{OUT}/second_pick_teams.csv")
json.dump(model, open(f"{OUT}/outcome_model.json", "w"), indent=1)
print(json.dumps(model, indent=1))
print(ok.groupby("seed").place.mean().round(2).to_dict())
print(cap.round(2).head(12).to_string()); print(cap.round(2).tail(6).to_string())
print(cap.round(2).loc[[1218]] if 1218 in cap.index else "")
print(sp.round(2).head(10).to_string())
