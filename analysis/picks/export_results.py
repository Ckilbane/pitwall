"""Turn analysis output into small JSON datasets ({rows, meta}) for the dashboard.
Usage: python3 -I export_results.py picks.csv out OUT_DIR"""
import json, os, sys
import numpy as np, pandas as pd

picks_csv, res_dir, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__))
code = [{"label": n, "value": open(os.path.join(HERE, n)).read(), "type": "code", "lang": "python"}
        for n in ("build_picks.py", "analyze_picks.py", "export_results.py")]
inp = {"label": "Input", "value": "PitWall data branch (published/2022-2026), FMA district events 2023-2026"}
R = json.load(open(f"{res_dir}/results.json"))
ch = pd.read_csv(f"{res_dir}/chosen.csv")
RL = {"1": "First pick", "2": "Second pick", "3": "Third pick (DCMP)"}

def write(name, rows):
    rows = json.loads(pd.DataFrame(rows).replace({np.nan: None}).to_json(orient="records"))
    json.dump({"rows": rows, "meta": [inp] + code}, open(f"{OUT}/{name}.json", "w"))
    print(name, len(rows))

# 1. hit rates
rows = []
for r in ["1", "2", "3"]:
    h = R["hits"][r]
    for key, lab in [("top_epa", "Best EPA"), ("top_opr", "Best OPR"), ("top_seed", "Best seed"), ("top_win", "Best win %")]:
        rows.append({"id": f"r{r}_{key}", "round": RL[r], "measure": lab, "share": round(h[key], 4), "picks": int(h["n"])})
write("hit_rates", rows)

# 2. model fit
names = {"EPA only": "EPA", "OPR only": "OPR", "Seed only": "Qual seed", "Win % only": "Qual win %",
         "+ relationships": "All combined"}
rows = []
for rk, rl in [("r1", "First pick"), ("r2", "Second & third picks")]:
    for k, lab in names.items():
        m = R["models"][rk][k]
        rows.append({"id": f"{rk}_{lab}", "round": rl, "model": lab, "pseudo_r2": round(m["r2"], 4), "top1": round(m["top1"], 4)})
write("model_fit", rows)

# 3. coefficients (odds multiplier) with bootstrap CI, full model
lab = {"epa_z": "EPA (+1 SD)", "seed_z": "Qual seed (+1 SD better)", "qual_winrate_z": "Qual win % (+1 SD)",
       "is_captain": "Is a lower captain", "prior_ally": "Allied with captain before", "partner_any": "Qual partner at this event",
       "same_state": "Same state as captain", "shared_log": "Shared event history (log)", "experience_log": "Team's event count (log)"}
rows = []
for rk, rl in [("r1", "First pick"), ("r2", "Second & third picks")]:
    m = R["models"][rk]["+ relationships"]
    for f, l in lab.items():
        if rk == "r2" and f == "is_captain":
            continue
        lo, hi = R["ci"][rk][f]
        rows.append({"id": f"{rk}_{f}", "round": rl, "factor": l, "odds_x": round(float(np.exp(m["coef"][f])), 3),
                     "lo": round(float(np.exp(lo)), 3), "hi": round(float(np.exp(hi)), 3)})
write("drivers", rows)

# 4. loyalty test
fl = {"prior_ally": "Allied before", "partner_any": "Qual partner here", "same_state": "Same state"}
rows = []
for k, v in R["loyalty"].items():
    rk, f = k.split("_", 1)
    rows.append({"id": k, "round": "First pick" if rk == "r1" else "Second & third picks", "relationship": fl[f],
                 "observed": v["observed"], "expected": round(v["expected"], 1), "sim_lo": v["sim_lo"], "sim_hi": v["sim_hi"],
                 "ratio": round(v["observed"] / v["expected"], 3), "ratio_lo": round(v["sim_lo"] / v["expected"], 3), "ratio_hi": round(v["sim_hi"] / v["expected"], 3), "p_value": round(v["p_value"], 3), "decisions": v["n"]})
write("loyalty", rows)

# 5. where the picked team ranked by EPA among available
rows = []
for r in [1, 2]:
    g = ch[ch["round"] == r] if r == 1 else ch[ch["round"] >= 2]
    for b in range(1, 7):
        lab_b = str(b) if b < 6 else "6+"
        n = (g.rank_epa == b).sum() if b < 6 else (g.rank_epa >= 6).sum()
        rows.append({"id": f"r{r}_{lab_b}", "round": "First pick" if r == 1 else "Second & third picks", "epa_rank": lab_b,
                     "share": round(n / len(g), 4), "picks": int(n)})
write("epa_rank_dist", rows)

# 6. by alliance seed (first pick)
rows = [{"alliance": int(x["alliance"]), "picks": int(x["n"]), "best_epa": round(x["top_epa"], 4), "took_captain": round(x["picked_captain"], 4)}
        for x in R["by_alliance_r1"]]
write("by_alliance", rows)

# 7. event type
rows = [{"id": f'{x["event_type"]}_{x["round"]}', "event_type": "DCMP" if x["event_type"] == "district_cmp" else "District event",
         "round": RL[str(x["round"])], "picks": int(x["n"]), "best_epa": round(x["top_epa"], 4), "median_epa_rank": x["med_rank_epa"]}
        for x in R["by_type"] if x["round"] in (1, 2)]
write("by_event_type", rows)

# 8. captains
rows = [{"team": int(x["captain"]), "events": int(x["events"]), "picks": int(x["picks"]), "median_epa_rank": x["med_rank_epa"],
         "best_epa": round(x["top_epa"], 3), "prior_ally": round(x["prior_ally"], 3), "qual_partner": round(x["partner"], 3)}
        for x in R["captains"]]
write("captains", rows)

# 9. repeat pairings
rows = [{"id": f'{int(x["captain"])}-{int(x["team"])}', "captain": int(x["captain"]), "picked": int(x["team"]), "events": int(x["events"])}
        for x in R["repeat_pairs"] if x["events"] >= 3]
write("repeat_pairs", rows)

# 10. summary counts
s = {"id": "all", "events": int(ch.event.nunique()), "picks": int(len(ch)), "first_picks": int((ch["round"] == 1).sum()),
     "later_picks": int((ch["round"] >= 2).sum()), "seasons": "2023-2026", "repeat_pairs_2plus": int(len(R["repeat_pairs"]))}
write("summary", [s])

# 11-12. captain rankings by pick quality (first picks; second picks)
d = pd.read_csv(picks_csv)
sd = d.drop_duplicates(["event", "team"]).groupby("event").epa.std()
def rank_round(rd, name):
    r1 = d[d["round"] == rd]
    best = r1.groupby("decision").agg(best_epa=("epa", "max"), best_opr=("opr", "max")).reset_index()
    c = r1[r1.chosen == 1].merge(best, on="decision")
    c["gap_sd"] = (c.best_epa - c.epa) / c.event.map(sd)
    c["top"] = (c.rank_epa == 1).astype(float)
    # draft position matters (serpentine order, pool size), so compare each pick with the average pick from the same slot
    slot = c.groupby("alliance")[["gap_sd", "top"]].transform("mean")
    c["gap_vs_slot"] = c.gap_sd - slot.gap_sd
    c["top_vs_slot"] = c.top - slot.top
    g = c.groupby("captain").agg(picks=("team", "size"), best_epa=("top", "mean"), best_opr=("rank_opr", lambda s: (s == 1).mean()),
                                 expected_best=("top", lambda s: 0), avg_epa_rank=("rank_epa", "mean"), epa_gap_sd=("gap_sd", "mean"),
                                 gap_vs_slot=("gap_vs_slot", "mean"), top_vs_slot=("top_vs_slot", "mean"))
    g["expected_best"] = g.best_epa - g.top_vs_slot
    g = g[g.picks >= 3].sort_values(["gap_vs_slot", "top_vs_slot"], ascending=[True, False]).reset_index()
    g.insert(0, "rank", range(1, len(g) + 1))
    rows = [{"rank": int(r["rank"]), "team": int(r.captain), "picks": int(r.picks), "best_epa": round(r.best_epa, 3),
             "expected_best": round(r.expected_best, 3), "best_opr": round(r.best_opr, 3), "avg_epa_rank": round(r.avg_epa_rank, 2),
             "epa_gap_sd": round(r.epa_gap_sd, 2), "gap_vs_slot": round(r.gap_vs_slot, 2)} for _, r in g.iterrows()]
    write(name, rows)
    return pd.DataFrame(rows)
r1r = rank_round(1, "first_pick_rank")
print(r1r.head(10).to_string()); print(r1r[r1r.team == 1218].to_string())
r2 = rank_round(2, "second_pick_rank")
print(r2.head(15).to_string()); print(r2.tail(5).to_string()); print(r2[r2.team == 1218].to_string())

# 13-15. playoff outcomes vs expectation (from outcomes.py output in RES_DIR2 = <res_dir>2)
res2 = res_dir.rstrip("/") + "2"
if os.path.exists(f"{res2}/outcome_model.json"):
    code.append({"label": "outcomes.py", "value": open(os.path.join(HERE, "outcomes.py")).read(), "type": "code", "lang": "python"})
    om = json.load(open(f"{res2}/outcome_model.json"))
    terms = {"seed": "Alliance seed (+1 lower)", "cap_z": "Captain EPA (+1 SD)", "p1_z": "First pick EPA (+1 SD)", "p2_z": "Second pick EPA (+1 SD)"}
    write("outcome_model", [{"id": k, "term": v, "places": round(om["coef_with_p2"][k], 3), "lo": round(om["coef_with_p2"][k] - 1.96 * om["se_with_p2"][k], 3),
                             "hi": round(om["coef_with_p2"][k] + 1.96 * om["se_with_p2"][k], 3), "alliances": om["n_alliances"],
                             "r2_without_p2": round(om["r2_without_p2"], 3), "r2_with_p2": round(om["r2_with_p2"], 3)} for k, v in terms.items()])
    cap = pd.read_csv(f"{res2}/captain_outcomes.csv").reset_index(drop=True)
    write("outcome_captains", [{"rank": i + 1, "team": int(r.captain), "alliances": int(r.alliances), "avg_place": round(r.avg_place, 2),
                                "avg_expected": round(r.avg_expected, 2), "beat_by": round(r.beat_by, 2), "wins": int(r.wins)} for i, r in cap.iterrows()])
    sp = pd.read_csv(f"{res2}/second_pick_teams.csv").reset_index(drop=True)
    write("outcome_second_teams", [{"rank": i + 1, "team": int(r.second_pick), "times_picked": int(r.times_picked), "avg_place": round(r.avg_place, 2),
                                    "beat_by": round(r.beat_by, 2)} for i, r in sp.iterrows()])

# 16-18. scouting skill signals (from scouting.py output in <res_dir>3)
res3 = res_dir.rstrip("/") + "3"
if os.path.exists(f"{res3}/scouting_summary.json"):
    code.append({"label": "scouting.py", "value": open(os.path.join(HERE, "scouting.py")).read(), "type": "code", "lang": "python"})
    S = json.load(open(f"{res3}/scouting_summary.json"))
    PO = pd.read_csv(f"{res3}/passovers.csv")
    rows = []
    for lab, g in [("All picks", PO), ("First pick", PO[PO["round"] == 1]), ("Second & third picks", PO[PO["round"] >= 2])]:
        v = g.chosen_vs_similar.dropna(); se = v.std() / np.sqrt(len(v))
        sim = g.dropna(subset=["null_rate"])
        rows.append({"id": lab, "group": lab, "passovers": int(len(g)), "compared": int(len(v)), "vs_similar": round(v.mean(), 3),
                     "lo": round(v.mean() - 1.96 * se, 3), "hi": round(v.mean() + 1.96 * se, 3),
                     "beat_skipped": round(g.chosen_beat_skipped.mean(), 3), "similar_beat_skipped": round(sim.null_rate.mean(), 3)})
    write("scouting_passover", rows)
    names = {"wins": "Wins above prediction", "rps": "Bonus RPs above prediction", "held": "Opponents held below prediction", "selection": "Pick hidden value (captains)"}
    rows = []
    for k, lab in names.items():
        rel = S["reliability"][k]
        if k in S["reliability"]["uncontrolled"]:
            rows.append({"id": f"{k}_raw", "metric": lab, "version": "Raw", "r": round(S["reliability"]["uncontrolled"][k], 3), "teams": rel["teams"]})
        rows.append({"id": f"{k}_ctl", "metric": lab, "version": "Controlled for robot strength" if k != "selection" else "Compared with similar-EPA teams",
                     "r": round(rel["r_2023_24_vs_2025_26"], 3), "teams": rel["teams"]})
    write("scouting_repeat", rows)
    g = PO.groupby("captain").agg(passovers=("decision", "size"), beat=("chosen_beat_skipped", "sum"), vs_similar=("chosen_vs_similar", "mean")).reset_index()
    g = g[g.passovers >= 4].sort_values(["vs_similar"], ascending=False)
    write("scouting_captains", [{"team": int(r.captain), "passovers": int(r.passovers), "beat_skipped": int(r.beat),
                                 "vs_similar": None if pd.isna(r.vs_similar) else round(r.vs_similar, 2)} for _, r in g.iterrows()])
