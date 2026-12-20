"""Build one row per (pick decision, available candidate) for FMA alliance selections.

Usage: python3 -I build_picks.py DATA_DIR OUT_CSV
DATA_DIR is a checkout of the PitWall `data` branch (uses published/<year>/).
"""
import csv, glob, gzip, json, os, sys
from collections import defaultdict
import numpy as np

DATA, OUT = sys.argv[1], sys.argv[2]
YEARS_HIST = [2022, 2023, 2024, 2025, 2026]
YEARS = [2023, 2024, 2025, 2026]


def load(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def cols(block):
    c = block["cols"]
    return [dict(zip(c, row)) for row in zip(*c.values())]


def opr(teams, matches, key):
    """Least-squares OPR from qual matches for score column `key` (red_<key>/blue_<key>)."""
    idx = {t: i for i, t in enumerate(teams)}
    rows, y = [], []
    for m in matches:
        if m["comp_level"] != "qm":
            continue
        for side in ("red", "blue"):
            v = m.get(f"{side}_{key}")
            if v is None:
                continue
            r = np.zeros(len(teams))
            for t in m[side]:
                if t in idx:
                    r[idx[t]] = 1
            rows.append(r); y.append(v)
    if not rows:
        return {t: np.nan for t in teams}
    A, b = np.array(rows), np.array(y, float)
    x = np.linalg.lstsq(A, b, rcond=None)[0]
    return dict(zip(teams, x))


# ---- load every event (all districts) for alliance history ----
events = []
state = {}
for y in YEARS_HIST:
    s = load(f"{DATA}/published/{y}/season.json.gz")
    for t in cols(s["teams"]):
        state.setdefault(t["team"], t["state"])
    for f in glob.glob(f"{DATA}/published/{y}/events/*.json.gz"):
        d = load(f)
        events.append(d)
events.sort(key=lambda d: (d["meta"]["start_date"], d["meta"]["key"]))

pair_alliances = defaultdict(list)   # frozenset(a,b) -> list of start_dates they were on an elim alliance
team_events = defaultdict(list)      # team -> list of (start_date, event_key)
for d in events:
    sd = d["meta"]["start_date"]
    for t in d["team_events"]["cols"]["team"]:
        team_events[t].append((sd, d["meta"]["key"]))
    for a in d["alliances"] or []:
        p = a["picks"]
        for i in range(len(p)):
            for j in range(i + 1, len(p)):
                pair_alliances[frozenset((p[i], p[j]))].append(sd)

out = []
dec_id = 0
for d in events:
    m = d["meta"]
    if m["district"] != "fma" or d["season"] not in YEARS or not d["alliances"]:
        continue
    sd, ek, yr = m["start_date"], m["key"], d["season"]
    te = cols(d["team_events"])
    epa = d["team_events"]["models"]["epa"]
    fast = d["team_events"]["models"]["fast"]
    for i, r in enumerate(te):
        r["epa"] = epa["epa_pre_elim"][i]
        r["fast_epa"] = fast["epa_pre_elim"][i]
    te = [r for r in te if (r["qual_count"] or 0) > 0]
    teams = [r["team"] for r in te]
    T = {r["team"]: r for r in te}
    matches = cols(d["matches"])
    oprs = {k: opr(teams, matches, k) for k in ("score", "auto", "teleop", "endgame")}

    # qual partnerships at this event
    partner = defaultdict(int)
    for mm in matches:
        if mm["comp_level"] != "qm":
            continue
        for side in ("red", "blue"):
            al = mm[side]
            for a_ in al:
                for b_ in al:
                    if a_ != b_:
                        partner[(a_, b_)] += 1

    al = d["alliances"]
    n_al = len(al)
    caps = [a["picks"][0] for a in al]
    rounds = max(len(a["picks"]) for a in al) - 1
    order = []
    for rnd in range(1, rounds + 1):
        seq = range(n_al) if rnd != 2 else range(n_al - 1, -1, -1)
        for k in seq:
            if len(al[k]["picks"]) > rnd:
                order.append((rnd, k))

    taken = set()
    for rnd, k in order:
        if rnd == 1:
            # captains 1..k declared; lower captains still pickable; earlier first picks gone
            unavailable = set(caps[: k + 1]) | taken
        else:
            unavailable = set(caps) | taken
        cap = caps[k]
        chosen = al[k]["picks"][rnd]
        pool = [t for t in teams if t not in unavailable]
        if chosen not in pool:
            print("WARN chosen not in pool", ek, rnd, k, chosen, file=sys.stderr)
            pool.append(chosen) if chosen in T else None
        if chosen not in T:
            taken.add(chosen); continue
        # within-pool ranks (1 = best)
        def prank(vals, reverse=True):
            s = sorted(pool, key=lambda t: vals[t], reverse=reverse)
            return {t: s.index(t) + 1 for t in s}
        r_epa = prank({t: T[t]["epa"] for t in pool})
        r_opr = prank({t: oprs["score"][t] for t in pool})
        r_win = prank({t: T[t]["qual_winrate"] for t in pool})
        r_seed = prank({t: -T[t]["rank"] for t in pool})
        dec_id += 1
        for t in pool:
            prior = [x for x in pair_alliances[frozenset((cap, t))] if x < sd]
            prior_season = [x for x in prior if x[:4] == str(yr)]
            shared = len({e for _, e in team_events[cap] if _ < sd} & {e for _, e in team_events[t] if _ < sd})
            out.append(dict(
                decision=dec_id, year=yr, event=ek, event_type=m["type"], week=m["week"],
                round=rnd, alliance=k + 1, captain=cap, team=t, chosen=int(t == chosen),
                pool_size=len(pool), is_captain=int(t in caps),
                epa=T[t]["epa"], fast_epa=T[t]["fast_epa"], opr=oprs["score"][t],
                auto_opr=oprs["auto"][t], teleop_opr=oprs["teleop"][t], endgame_opr=oprs["endgame"][t],
                seed=T[t]["rank"], qual_winrate=T[t]["qual_winrate"], rps_per_match=T[t]["rps_per_match"],
                rank_epa=r_epa[t], rank_opr=r_opr[t], rank_win=r_win[t], rank_seed=r_seed[t],
                prior_alliances=len(prior), prior_alliances_season=len(prior_season),
                shared_events=shared,
                prior_events=sum(1 for x, _ in team_events[t] if x < sd),
                captain_prior_events=sum(1 for x, _ in team_events[cap] if x < sd),
                same_state=int(state.get(t) == state.get(cap) and state.get(t) is not None),
                qual_partner=partner[(cap, t)],
                chosen_team=chosen,
            ))
        taken.add(chosen)

os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
with open(OUT, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader(); w.writerows(out)
print("decisions", dec_id, "rows", len(out))
