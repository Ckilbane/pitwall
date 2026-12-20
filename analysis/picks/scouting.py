"""Scouting skill signals for FMA teams, 2023-2026.

Usage: python3 -I scouting.py DATA_DIR PICKS_CSV OUT_DIR

1. Match strategy: for every match an FMA team played (any event), compare the result with PitWall's pre-match
   EPA prediction: wins above expected, bonus RPs above expected, and opponents held below their predicted score.
   Wins and RPs are adjusted for the team's own EPA growth during the event, so a robot that simply got better
   isn't counted as good strategy.
2. Selection: for each FMA pick, how much the picked team's EPA at its next event beat what its current EPA
   predicted (hidden value), and when the captain skipped the top-EPA team, whether the pick ended up stronger.
Every team score is shrunk toward the average by its own noise (empirical Bayes), and each metric gets a
repeatability check: does a team's 2023-24 score predict its 2025-26 score?
"""
import glob, gzip, json, os, sys
from collections import defaultdict
import numpy as np, pandas as pd

DATA, PICKS, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)
SEASONS = (2023, 2024, 2025, 2026)

def load(p):
    with gzip.open(p, "rt") as f:
        return json.load(f)

def cols(block):
    c = block["cols"]
    return [dict(zip(c, row)) for row in zip(*c.values())]

fma = set()
for y in SEASONS:
    for t in cols(load(f"{DATA}/published/{y}/season.json.gz")["teams"]):
        if t["district"] == "fma":
            fma.add(t["team"])

# ---------- pass 1: per-event data ----------
te_rows, mrows, ev_sd = [], [], {}
for y in SEASONS:
    for f in glob.glob(f"{DATA}/published/{y}/events/*.json.gz"):
        d = load(f); m = d["meta"]; ek = m["key"]
        te = d["team_events"]; tc = te["cols"]; em = te["models"]["epa"]
        pre = {t: em["epa_pre_elim"][i] for i, t in enumerate(tc["team"]) if (tc["qual_count"][i] or 0) > 0 and em["epa_pre_elim"][i] is not None}
        if len(pre) < 6:
            continue
        sd = float(np.std(list(pre.values()), ddof=1)); ev_sd[ek] = sd
        for t, v in pre.items():
            te_rows.append(dict(season=y, event=ek, start=m["start_date"], team=t, epa=v, sd=sd))
        if not (set(pre) & fma):
            continue
        mc = d["matches"]["cols"]; mm = d["matches"]["models"]["epa"]
        tmc = d["team_matches"]["cols"]; tme = d["team_matches"]["models"]["epa"]
        first_epa = {}
        order = sorted(range(len(tmc["m"])), key=lambda i: tmc["m"][i])
        for i in order:
            t = tmc["team"][i]
            if t not in first_epa and tme["epa"][i] is not None:
                first_epa[t] = tme["epa"][i]
        qs = [mc["red_score"][i] for i in range(len(mc["key"])) if mc["comp_level"][i] == "qm" and mc["red_score"][i] is not None]
        qs += [mc["blue_score"][i] for i in range(len(mc["key"])) if mc["comp_level"][i] == "qm" and mc["blue_score"][i] is not None]
        score_sd = float(np.std(qs, ddof=1)) if len(qs) > 10 else np.nan
        for i in range(len(mc["key"])):
            p = mm["epa_win_prob"][i]; w = mc["winner"][i]
            if p is None or w not in ("red", "blue", "tie"):
                continue
            for side, opp in (("red", "blue"), ("blue", "red")):
                pw = p if side == "red" else 1 - p
                act = 1.0 if w == side else 0.5 if w == "tie" else 0.0
                rp_act = rp_pred = 0.0; rp_n = 0
                if mc["comp_level"][i] == "qm":
                    for k in (1, 2, 3):
                        a_ = mc.get(f"{side}_rp_{k}", [None] * (i + 1))[i]; p_ = mm.get(f"epa_{side}_rp_{k}_pred", [None] * (i + 1))[i]
                        if a_ is not None and p_ is not None:
                            rp_act += float(a_); rp_pred += p_; rp_n += 1
                opp_pred = mm[f"epa_{opp}_score_pred"][i]; opp_act = mc[f"{opp}_score"][i]
                held = (opp_pred - opp_act) / score_sd if opp_pred is not None and opp_act is not None and score_sd == score_sd and score_sd > 0 else np.nan
                for t in mc[side][i]:
                    if t in fma:
                        mrows.append(dict(season=y, event=ek, team=t, level="qual" if mc["comp_level"][i] == "qm" else "elim",
                                          win_above=act - pw, rp_above=(rp_act - rp_pred) if rp_n else np.nan, held=held,
                                          growth=((pre.get(t, np.nan) - first_epa.get(t, np.nan)) / sd) if t in first_epa else np.nan))

TE = pd.DataFrame(te_rows); M = pd.DataFrame(mrows)
print("matches", len(M), "team-events", M.groupby(["team", "event"]).ngroups, file=sys.stderr)

# ---------- empirical Bayes shrinkage ----------
def eb(df, key, val, w="n"):
    """df: one row per unit (team-event) with mean `val` and count `w`. Returns per-key shrunk mean, raw mean, n, and reliability."""
    noise = df[val].var() if len(df) > 2 else np.nan
    g = df.groupby(key).apply(lambda x: pd.Series({"raw": np.average(x[val], weights=x[w]), "n": x[w].sum(), "units": len(x)}))
    # per-observation noise variance from unit-level spread around team means
    resid = df[val] - df[key].map(g.raw)
    s2_unit = (resid ** 2 * df[w]).sum() / max(1, (len(df) - len(g)))       # variance of one observation
    se2 = s2_unit / g.n
    tau2 = max(1e-9, g.raw.var() - se2.mean())
    k = tau2 / (tau2 + se2)
    g["shrunk"] = g.raw.mean() + k * (g.raw - g.raw.mean())
    g["reliability"] = k
    return g, float(tau2)

def repeatability(df, key, val, w="n"):
    a = df[df.season <= 2024].groupby(key).apply(lambda x: np.average(x[val], weights=x[w]) if x[w].sum() >= 15 else np.nan)
    b = df[df.season >= 2025].groupby(key).apply(lambda x: np.average(x[val], weights=x[w]) if x[w].sum() >= 15 else np.nan)
    j = pd.concat([a, b], axis=1).dropna()
    return (float(j.corr().iloc[0, 1]) if len(j) > 5 else np.nan), int(len(j))

R = {"reliability": {}}
# team-event level for match metrics
agg = M.groupby(["team", "event", "season"]).agg(n=("win_above", "size"), win_above=("win_above", "mean"), rp_above=("rp_above", "mean"),
                                                 rp_n=("rp_above", "count"), held=("held", "mean"), growth=("growth", "first")).reset_index()
agg = agg.dropna(subset=["growth"])
# team strength at the event (pre-elim EPA, z within event): EPA predictions run a little low for strong teams,
# so strength is controlled for along with growth during the event
TE["z"] = (TE.epa - TE.groupby("event").epa.transform("mean")) / TE.sd
agg = agg.merge(TE[["event", "team", "z"]], on=["event", "team"], how="left").dropna(subset=["z"])
for v in ("win_above", "rp_above", "held"):
    ok = agg[v].notna()
    X = np.column_stack([np.ones(ok.sum()), agg.loc[ok, "growth"], agg.loc[ok, "z"], agg.loc[ok, "z"] ** 2])
    w = np.sqrt(agg.loc[ok, "n"].to_numpy())
    b, *_ = np.linalg.lstsq(X * w[:, None], agg.loc[ok, v].to_numpy() * w, rcond=None)
    R[f"{v}_controls"] = dict(zip(["const", "growth", "z", "z2"], map(float, b)))

# carry the growth adjustment down to each match, then shrink at match level
M = M.merge(agg[["team", "event", "growth", "z"]].rename(columns={"growth": "g_te"}), on=["team", "event"], how="inner")
for v in ("win_above", "rp_above", "held"):
    c = R[f"{v}_controls"]
    M[v + "_adj"] = M[v] - (c["const"] + c["growth"] * M.g_te + c["z"] * M.z + c["z2"] * M.z ** 2)
def eb_match(df, val):
    d = df.dropna(subset=[val])
    g = d.groupby("team")[val].agg(["mean", "count", "var"])
    s2 = ((d[val] - d.team.map(g["mean"])) ** 2).sum() / max(1, len(d) - len(g))   # within-team, per-match noise
    se2 = s2 / g["count"]
    big = g["count"] >= 30
    tau2 = max(1e-9, g.loc[big, "mean"].var() - se2[big].mean())
    k = tau2 / (tau2 + se2)
    mu = np.average(g["mean"], weights=g["count"])
    return pd.DataFrame({"raw": g["mean"], "n": g["count"], "shrunk": mu + k * (g["mean"] - mu), "reliability": k}), tau2
teams = None
for v, lab in (("win_above_adj", "wins"), ("rp_above_adj", "rps"), ("held_adj", "held")):
    g, tau2 = eb_match(M, v)
    d = M.dropna(subset=[v])
    a = d[d.season <= 2024].groupby("team")[v].agg(["mean", "count"]); b = d[d.season >= 2025].groupby("team")[v].agg(["mean", "count"])
    j = a[a["count"] >= 30][["mean"]].join(b[b["count"] >= 30][["mean"]], rsuffix="_b", how="inner")
    # same check with no controls, to show how much of the raw signal was just robot strength
    raw_v = {"win_above_adj": "win_above", "rp_above_adj": "rp_above", "held_adj": "held"}[v]
    dr = M.dropna(subset=[raw_v])
    ar = dr[dr.season <= 2024].groupby("team")[raw_v].agg(["mean", "count"]); br = dr[dr.season >= 2025].groupby("team")[raw_v].agg(["mean", "count"])
    jr = ar[ar["count"] >= 30][["mean"]].join(br[br["count"] >= 30][["mean"]], rsuffix="_b", how="inner")
    R["reliability"].setdefault("uncontrolled", {})[lab] = float(jr.corr().iloc[0, 1])
    R["reliability"][lab] = {"r_2023_24_vs_2025_26": float(j.corr().iloc[0, 1]), "teams": int(len(j)), "between_team_sd": float(np.sqrt(tau2)),
                             "median_reliability": float(g.reliability[g.n >= 30].median())}
    g = g.rename(columns={c: f"{lab}_{c}" for c in g.columns})
    teams = g if teams is None else teams.join(g, how="outer")

# ---------- selection: hidden value and pass-overs ----------
TE = TE.sort_values(["team", "start"])
TE["next_epa"] = TE.groupby(["team", "season"]).epa.shift(-1)
nxt = TE.set_index(["event", "team"])[["next_epa", "epa", "sd", "season"]]
P = pd.read_csv(PICKS)
P = P.join(nxt[["next_epa"]], on=["event", "team"])
P["sd_ev"] = P.event.map(ev_sd)
P["z_now"] = P.epa / P.sd_ev
P["z_next"] = P.next_epa / P.sd_ev
P["surprise"] = P.z_next - P.z_now
# expected surprise for a team at this EPA level (regression to the mean, season-wide improvement)
cand = P.dropna(subset=["surprise"]).drop_duplicates(["event", "team"])
fit = {}
for y, g in cand.groupby("year"):
    ev_mean = g.groupby("event").z_now.transform("mean")
    fit[y] = np.polyfit(g.z_now - ev_mean, g.surprise, 1)
P["ev_mean"] = P.groupby("event").z_now.transform("mean")
P["hidden"] = P.apply(lambda r: r.surprise - np.polyval(fit[r.year], r.z_now - r.ev_mean) if r.year in fit and r.surprise == r.surprise else np.nan, axis=1)
ch = P[P.chosen == 1].copy()
pool_mean = P.groupby("decision").hidden.mean()
ch["hidden_vs_pool"] = ch.hidden - ch.decision.map(pool_mean)
R["selection"] = {"picks_with_next_event": int(ch.hidden.notna().sum()),
                  "mean_hidden_first": float(ch[ch["round"] == 1].hidden.mean()), "mean_hidden_later": float(ch[ch["round"] >= 2].hidden.mean()),
                  "se_hidden_first": float(ch[ch["round"] == 1].hidden.std() / np.sqrt(ch[ch["round"] == 1].hidden.count())),
                  "se_hidden_later": float(ch[ch["round"] >= 2].hidden.std() / np.sqrt(ch[ch["round"] >= 2].hidden.count()))}
# pass-overs: captain skipped the top-EPA team
po = []
for dec, g in P.groupby("decision"):
    c = g[g.chosen == 1].iloc[0]
    if c.rank_epa == 1:
        continue
    top = g[g.rank_epa == 1].iloc[0]
    if pd.isna(c.z_next) or pd.isna(top.z_next):
        continue
    others = g[(g.chosen == 0) & (g.rank_epa > 1) & g.z_next.notna() & ((g.z_now - c.z_now).abs() <= 0.25)]
    po.append(dict(decision=dec, captain=c.captain, round=c["round"], chosen=c.team, skipped=top.team,
                   gap_now=top.z_now - c.z_now, gap_next=top.z_next - c.z_next,
                   chosen_beat_skipped=int(c.z_next > top.z_next),
                   null_rate=float((others.z_next > top.z_next).mean()) if len(others) else np.nan,
                   closed=(top.z_now - c.z_now) - (top.z_next - c.z_next),
                   null_closed=float(((top.z_now - others.z_now) - (top.z_next - others.z_next)).mean()) if len(others) else np.nan,
                   chosen_vs_similar=float((c.z_next - c.z_now) - (others.z_next - others.z_now).mean()) if len(others) else np.nan))
PO = pd.DataFrame(po)
R["passovers"] = {"n": int(len(PO)), "chosen_beat_skipped": float(PO.chosen_beat_skipped.mean()), "null_rate": float(PO.null_rate.mean()), "vs_similar": float(PO.chosen_vs_similar.mean()),
                  "vs_similar_se": float(PO.chosen_vs_similar.std() / np.sqrt(PO.chosen_vs_similar.count())), "n_with_similar": int(PO.chosen_vs_similar.count()),
                  "mean_gap_now": float(PO.gap_now.mean()), "mean_gap_next": float(PO.gap_next.mean()),
                  "by_round": PO.groupby(PO["round"].clip(upper=2)).agg(n=("decision", "size"), beat=("chosen_beat_skipped", "mean"),
                                                                     null=("null_rate", "mean"), closed=("closed", "mean"), null_closed=("null_closed", "mean"),
                                                                     vs_similar=("chosen_vs_similar", "mean"), vs_similar_se=("chosen_vs_similar", lambda s: s.std() / np.sqrt(s.count()))).reset_index().to_dict("records")}
# captain-level selection score: hidden value of their picks relative to their pool, shrunk
cs = ch.dropna(subset=["hidden_vs_pool"]).copy(); cs["n"] = 1; cs["season"] = cs.year
g, tau2 = eb(cs, "captain", "hidden_vs_pool")
r, nt = repeatability(cs.assign(n=1), "captain", "hidden_vs_pool") if False else (np.nan, 0)
a = cs[cs.season <= 2024].groupby("captain").hidden_vs_pool.mean(); b = cs[cs.season >= 2025].groupby("captain").hidden_vs_pool.mean()
j = pd.concat([a, b], axis=1).dropna()
R["reliability"]["selection"] = {"r_2023_24_vs_2025_26": float(j.corr().iloc[0, 1]) if len(j) > 5 else None, "teams": int(len(j)), "between_team_sd": float(np.sqrt(tau2))}
sel = g.rename(columns={c: f"sel_{c}" for c in g.columns})
pov = PO.groupby("captain").agg(passovers=("decision", "size"), passover_wins=("chosen_beat_skipped", "sum"))
teams = teams.join(sel, how="outer").join(pov, how="left")
teams.index.name = "team"
teams = teams[teams.index.isin(fma)]
teams.to_csv(f"{OUT}/scouting_teams.csv")
PO.to_csv(f"{OUT}/passovers.csv", index=False)
json.dump(R, open(f"{OUT}/scouting_summary.json", "w"), indent=1, default=float)
print(json.dumps(R, indent=1, default=float))
