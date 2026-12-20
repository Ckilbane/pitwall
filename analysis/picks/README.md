# FMA alliance pick tendencies

Treats every FMA alliance pick (2023-2026) as a choice among the teams still available, then asks what
predicts the pick: pre-elim EPA, qual OPR, qual seed, qual win %, or relationships (past alliances,
qual partners, same state, shared event history).

Needs a checkout of the `data` branch. numpy, scipy and pandas only.

```
python3 -I analysis/picks/build_picks.py DATA_DIR picks.csv     # one row per (pick, available team)
python3 -I analysis/picks/analyze_picks.py picks.csv out        # hit rates, conditional logit, loyalty simulation
python3 -I analysis/picks/outcomes.py DATA_DIR out2              # playoff finish vs seed + top-two EPA
python3 -I analysis/picks/scouting.py DATA_DIR picks.csv out3      # scouting skill signals (match strategy, pass-overs)
python3 -I analysis/picks/export_results.py picks.csv out ds    # small JSON datasets for the report page (reads out, out2, out3)
```

Notes
- Pool rebuilt in serpentine order (R1 1->8, R2 8->1, R3 1->8). TBA lists final captains only, so a
  merged captain is detected as one of the best (8 - k) seeds left when alliance k picks.
- All measures are z-scored within each event. Loyalty test compares actual relationship picks to
  2,000 simulations from a strength-only model. CIs are an event-level bootstrap (200 draws).
