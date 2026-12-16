"""Genera CSV sintéticos con el formato de football-data.co.uk para probar sin red."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def make(root: Path, div: str, start_years, seed=0):
    rng = np.random.default_rng(seed + (0 if div == "SP1" else 1))
    teams_all = [f"{div}T{i:02d}" for i in range(26)]
    att = dict(zip(teams_all, rng.normal(0, 0.3, 26)))
    dfn = dict(zip(teams_all, rng.normal(0, 0.25, 26)))
    cf = dict(zip(teams_all, rng.normal(0, 0.15, 26)))
    kf = dict(zip(teams_all, rng.normal(0, 0.15, 26)))
    refs = [f"R{i} Ref{i}" for i in range(18)]
    rf = dict(zip(refs, rng.normal(0, 0.15, 18)))
    for y in start_years:
        teams = teams_all[(y % 6):(y % 6) + 20]
        rows = []
        day = dt.date(y, 8, 15)
        pairs = [(h, a) for h in teams for a in teams if h != a]
        rng.shuffle(pairs)
        for i, (h, a) in enumerate(pairs):
            d = day + dt.timedelta(days=int(i / 10) * 7 // 2 * 1)
            if d > dt.date.today():
                break
            lh = np.exp(0.25 + 0.2 + att[h] - dfn[a] * -1 * -1)
            la = np.exp(0.25 + att[a] + dfn[h] * 1)
            hg, ag = rng.poisson(lh), rng.poisson(la)
            hst = rng.poisson(lh * 3.2); ast = rng.poisson(la * 3.2)
            r = refs[rng.integers(len(refs))]
            hc = rng.poisson(np.exp(1.65 + cf[h] - 0.1 * cf[a])); ac = rng.poisson(np.exp(1.5 + cf[a]))
            hy = rng.poisson(np.exp(0.6 + kf[h] + rf[r])); ay = rng.poisson(np.exp(0.75 + kf[a] + rf[r]))
            hr, ar = rng.binomial(1, 0.07), rng.binomial(1, 0.08)
            row = {"Div": div, "Date": d.strftime("%d/%m/%Y"), "Time": "20:00", "HomeTeam": h, "AwayTeam": a,
                   "FTHG": hg, "FTAG": ag, "HS": hst * 3, "AS": ast * 3, "HST": hst, "AST": ast, "HC": hc,
                   "AC": ac, "HY": hy, "AY": ay, "HR": hr, "AR": ar}
            if div == "E0":
                row["Referee"] = r
            pr = np.array([0.45, 0.27, 0.28]) + rng.normal(0, 0.03, 3)
            pr = np.clip(pr, 0.05, 1); pr /= pr.sum()
            row.update({"AvgCH": round(1 / pr[0] * 0.95, 2), "AvgCD": round(1 / pr[1] * 0.95, 2),
                        "AvgCA": round(1 / pr[2] * 0.95, 2), "AvgC>2.5": 1.9, "AvgC<2.5": 1.95})
            rows.append(row)
        code = f"{y % 100:02d}{(y + 1) % 100:02d}"
        out = root / code
        out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_csv(out / f"{div}.csv", index=False)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    cur = dt.date.today().year if dt.date.today().month >= 7 else dt.date.today().year - 1
    for div in ("SP1", "E0"):
        make(root, div, range(cur - 6, cur + 1))
