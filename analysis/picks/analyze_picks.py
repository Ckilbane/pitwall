"""Analyze FMA pick tendencies. Usage: python3 -I analyze_picks.py picks.csv OUT_DIR"""
import json, sys, os
import numpy as np, pandas as pd
from scipy.optimize import minimize

df = pd.read_csv(sys.argv[1]); OUT = sys.argv[2]; os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(1218)

# within-event z-scores (event-wide, all teams that played quals; approximated by round-1 first pool)
def ez(col):
    base = df.sort_values("pool_size", ascending=False).drop_duplicates(["event", "team"])
    st = base.groupby("event")[col].agg(["mean", "std"])
    return (df[col] - df.event.map(st["mean"])) / df.event.map(st["std"])

for c in ["epa", "fast_epa", "opr", "auto_opr", "teleop_opr", "endgame_opr", "qual_winrate", "rps_per_match"]:
    df[c + "_z"] = ez(c)
df["seed_z"] = -ez("seed")              # higher = better seed
# TBA alliance lists show final captains only, so a captain who was picked (a merger) is hidden.
# At round-1 pick for alliance k, the still-unpicked lower captains are the best (8 - k) seeds left in the pool.
df["is_captain"] = ((df["round"] == 1) & (df.rank_seed <= 8 - df.alliance)).astype(int)
df["experience_log"] = np.log1p(df.prior_events)
df["prior_ally"] =(df.prior_alliances > 0).astype(int)
df["prior_ally_season"] = (df.prior_alliances_season > 0).astype(int)
df["shared_log"] = np.log1p(df.shared_events)
df["partner_any"] = (df.qual_partner > 0).astype(int)
df = df.fillna({c: 0 for c in df.columns if c.endswith("_z")})

def clogit(d, feats):
    X = d[feats].to_numpy(float); y = d.chosen.to_numpy(); g = d.decision.to_numpy()
    _, gi = np.unique(g, return_inverse=True); G = gi.max() + 1
    def nll(b):
        u = X @ b; mx = np.zeros(G); np.maximum.at(mx, gi, u) if False else None
        mx = pd.Series(u).groupby(gi).transform("max").to_numpy()
        e = np.exp(u - mx); s = np.bincount(gi, e, G)
        lse = np.log(s) + pd.Series(mx).groupby(gi).first().to_numpy()
        ll = (u * y).sum() - lse.sum()
        p = e / s[gi]
        grad = X.T @ (y - p)
        return -ll, -grad
    r = minimize(nll, np.zeros(len(feats)), jac=True, method="BFGS")
    b = r.x; u = X @ b
    p = np.exp(u - pd.Series(u).groupby(gi).transform("max").to_numpy()); p /= np.bincount(gi, p, G)[gi]
    ll0 = -np.log(np.bincount(gi, minlength=G)).sum()
    top = pd.DataFrame({"g": gi, "p": p, "y": y}).sort_values("p", ascending=False).groupby("g").head(1).y.mean()
    try: se = np.sqrt(np.diag(r.hess_inv))
    except Exception: se = np.full(len(b), np.nan)
    return dict(coef=dict(zip(feats, b)), se=dict(zip(feats, se)), ll=-r.fun, ll0=ll0,
                r2=1 - (-r.fun) / ll0, top1=top, k=len(feats), aic=2 * len(feats) + 2 * r.fun, p=p)

def boot(d, feats, n=200):
    evs = d.event.unique(); out = []
    for _ in range(n):
        pick = rng.choice(evs, len(evs))
        parts = []
        for j, e in enumerate(pick):
            x = d[d.event == e].copy(); x["decision"] = x.decision * 1000 + j; parts.append(x)
        out.append(list(clogit(pd.concat(parts), feats)["coef"].values()))
    return np.percentile(np.array(out), [2.5, 97.5], axis=0)

R = {}
ch = df[df.chosen == 1]
# --- hit rates
hits = {}
for rnd, g in [("all", ch), ("1", ch[ch["round"] == 1]), ("2", ch[ch["round"] == 2]), ("3", ch[ch["round"] == 3])]:
    hits[rnd] = dict(n=len(g), top_epa=(g.rank_epa == 1).mean(), top3_epa=(g.rank_epa <= 3).mean(),
                     top_opr=(g.rank_opr == 1).mean(), top_seed=(g.rank_seed == 1).mean(), top_win=(g.rank_win == 1).mean(),
                     med_rank_epa=g.rank_epa.median(), med_rank_seed=g.rank_seed.median(), med_rank_win=g.rank_win.median(),
                     med_pool=g.pool_size.median(), prior_ally=g.prior_ally.mean(), partner=g.partner_any.mean(),
                     same_state=g.same_state.mean(), picked_captain=g.is_captain.mean())
R["hits"] = hits
# baseline shares of relationship features among the pool (uniform pick)
R["pool_rates"] = {k: df.groupby("decision")[k].mean().mean() for k in ["prior_ally", "partner_any", "same_state"]}

# --- model comparison by round
perf = ["epa_z", "seed_z", "qual_winrate_z"]
rel = ["prior_ally", "partner_any", "same_state", "shared_log", "experience_log"]
specs = {"EPA only": ["epa_z"], "OPR only": ["opr_z"], "Seed only": ["seed_z"], "Win % only": ["qual_winrate_z"],
         "EPA + seed + win%": perf, "+ captain flag": perf + ["is_captain"],
         "+ experience": perf + ["is_captain", "experience_log"], "+ relationships": perf + ["is_captain"] + rel}
models = {}
for rlab, d in [("r1", df[df["round"] == 1]), ("r2", df[df["round"] >= 2])]:
    models[rlab] = {}
    for name, f in specs.items():
        m = clogit(d, f); m.pop("p"); models[rlab][name] = m
R["models"] = models
full = perf + ["is_captain"] + rel
R["ci"] = {}
for rlab, d in [("r1", df[df["round"] == 1]), ("r2", df[df["round"] >= 2])]:
    lo, hi = boot(d, full)
    R["ci"][rlab] = {f: [lo[i], hi[i]] for i, f in enumerate(full)}

# component roles for second picks
d2 = df[df["round"] >= 2]
R["components_r2"] = clogit(d2, ["auto_opr_z", "teleop_opr_z", "endgame_opr_z", "seed_z", "qual_winrate_z"])
R["components_r2"].pop("p")
d1 = df[df["round"] == 1]
R["components_r1"] = clogit(d1, ["auto_opr_z", "teleop_opr_z", "endgame_opr_z", "seed_z", "qual_winrate_z"])
R["components_r1"].pop("p")

# --- loyalty simulation under performance-only model
loy = {}
for rlab, d in [("r1", df[df["round"] == 1]), ("r2", df[df["round"] >= 2])]:
    m = clogit(d, perf + ["is_captain", "experience_log"]); p = m["p"]
    for feat in ["prior_ally", "partner_any", "same_state"]:
        obs = int((d.chosen * d[feat]).sum())
        exp = float((p * d[feat]).sum())
        # simulate
        dd = d[["decision"]].copy(); dd["p"] = p; dd["f"] = d[feat].values
        sims = []
        groups = [(g.p.values, g.f.values) for _, g in dd.groupby("decision")]
        for _ in range(2000):
            sims.append(sum(f[rng.choice(len(pp), p=pp / pp.sum())] for pp, f in groups))
        sims = np.array(sims)
        loy[f"{rlab}_{feat}"] = dict(observed=obs, expected=exp, p_value=float((sims >= obs).mean()),
                                     sim_lo=float(np.percentile(sims, 2.5)), sim_hi=float(np.percentile(sims, 97.5)), n=int(d.decision.nunique()))
R["loyalty"] = loy

# --- by year and event type (round 1 and 2 EPA-top rates)
R["by_year"] = ch.groupby(["year", "round"]).agg(n=("team", "size"), top_epa=("rank_epa", lambda s: (s == 1).mean()),
                                                  med_rank_epa=("rank_epa", "median"), prior_ally=("prior_ally", "mean")).reset_index().to_dict("records")
R["by_type"] = ch.groupby(["event_type", "round"]).agg(n=("team", "size"), top_epa=("rank_epa", lambda s: (s == 1).mean()),
                                                       med_rank_epa=("rank_epa", "median")).reset_index().to_dict("records")
R["by_alliance_r1"] = ch[ch["round"] == 1].groupby("alliance").agg(n=("team", "size"), top_epa=("rank_epa", lambda s: (s == 1).mean()),
                                                                  picked_captain=("is_captain", "mean")).reset_index().to_dict("records")

# --- captain profiles (teams with >= 4 captaincies)
caps = ch.groupby("captain").agg(picks=("team", "size"), events=("event", "nunique"),
                                 med_rank_epa=("rank_epa", "median"), top_epa=("rank_epa", lambda s: (s == 1).mean()),
                                 prior_ally=("prior_ally", "mean"), partner=("partner_any", "mean"))
caps = caps[caps.events >= 4].sort_values("events", ascending=False)
R["captains"] = caps.reset_index().to_dict("records")
# repeat pairings: same captain->team chosen at 2+ events
rep = ch.groupby(["captain", "team"]).event.nunique()
R["repeat_pairs"] = rep[rep >= 2].sort_values(ascending=False).reset_index().rename(columns={"event": "events"}).to_dict("records")

ch.to_csv(f"{OUT}/chosen.csv", index=False)
json.dump(R, open(f"{OUT}/results.json", "w"), indent=1, default=float)
print(json.dumps({k: R[k] for k in ["hits", "pool_rates", "loyalty"]}, indent=1, default=float))
for r in models:
    for n, m in models[r].items():
        print(r, n, "R2=%.3f top1=%.3f aic=%.0f" % (m["r2"], m["top1"], m["aic"]), {k: round(v, 2) for k, v in m["coef"].items()})
print(json.dumps(R["ci"], indent=0, default=float))
