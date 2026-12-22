"""Estudio: ¿mejora el pronóstico si se tiene en cuenta la alineación titular?

Sin mirar el futuro: el modelo de goles se ajusta cada semana solo con partidos anteriores; el peso de cada jugador
sale solo de partidos anteriores de su equipo. Los coeficientes del efecto de la alineación se ajustan con las
temporadas antiguas y se miden en las recientes, que el ajuste no ha visto.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math

import numpy as np
import pandas as pd
from scipy import optimize, stats

from . import config, lineups
from .evaluation import _GoalsOnly
from .forecast import load_params

log = logging.getLogger(__name__)


def collect(league: str, hist: pd.DataFrame, seasons: list[int], params: dict) -> pd.DataFrame:
    known = set(hist["home"]) | set(hist["away"])
    start = dt.date(seasons[0], 7, 1)
    lus = lineups.history(league, start, dt.date.today(), known)
    by_key = {(x["date"], x["home"], x["away"]): x["lineup"] for x in lus}
    # ESPN fecha en hora de EE. UU.: se admite un día de diferencia
    def find(date, h, a):
        for dd in (0, -1, 1):
            k = ((pd.Timestamp(date) + pd.Timedelta(days=dd)).strftime("%Y-%m-%d"), h, a)
            if k in by_key:
                return by_key[k]
        return None

    test = hist[hist["season"].isin(seasons)].copy()
    test["date"] = pd.to_datetime(test["date"])
    test = test.sort_values("date")
    mem = lineups.TeamMemory()
    rows = []
    cur, end = test["date"].min().normalize(), test["date"].max() + pd.Timedelta(days=1)
    while cur < end:
        nxt = cur + pd.Timedelta(days=7)
        chunk = test[(test["date"] >= cur) & (test["date"] < nxt)]
        if len(chunk):
            try:
                lm = _GoalsOnly(hist, cur.date(), params).goals
            except ValueError:
                lm = None
            for r in chunk.itertuples(index=False):
                lu = find(r.date, r.home, r.away)
                if lu is None:
                    continue
                if lm is not None:
                    fh = mem.features(r.home, lu["home"])
                    fa = mem.features(r.away, lu["away"])
                    if fh and fa:
                        lh, la = lm.rates(r.home, r.away)
                        rows.append({"date": r.date, "season": r.season, "home": r.home, "away": r.away,
                                     "hg": r.hg, "ag": r.ag, "lh": lh, "la": la, "rho": lm.params["rho"],
                                     **{f"h_{k}": v for k, v in fh.items()}, **{f"a_{k}": v for k, v in fa.items()}})
                # se añade después de usarlo
                mem.add(r.home, lu["home"])
                mem.add(r.away, lu["away"])
        cur = nxt
    return pd.DataFrame(rows)


def _mults(d: pd.DataFrame, b) -> tuple[np.ndarray, np.ndarray]:
    a_att, a_def, a_gk = b
    mh = np.exp(-a_att * d["h_x_att"] + a_def * d["a_x_def"] + a_gk * d["a_x_gk"])
    ma = np.exp(-a_att * d["a_x_att"] + a_def * d["h_x_def"] + a_gk * d["h_x_gk"])
    return mh.values, ma.values


def _goal_ll(d, b):
    mh, ma = _mults(d, b)
    lh, la = d["lh"].values * mh, d["la"].values * ma
    return float(np.sum(stats.poisson.logpmf(d["hg"], lh) + stats.poisson.logpmf(d["ag"], la)))


def _probs(lh, la, rho):
    g = np.arange(11)
    m = np.outer(stats.poisson.pmf(g, lh), stats.poisson.pmf(g, la))
    m[0, 0] *= 1 - lh * la * rho
    m[0, 1] *= 1 + lh * rho
    m[1, 0] *= 1 + la * rho
    m[1, 1] *= 1 - rho
    m = np.clip(m, 0, None)
    m /= m.sum()
    i, j = np.indices(m.shape)
    return m[i > j].sum(), m[i == j].sum(), m[i < j].sum(), m[(i + j) > 2.5].sum()


def score(d: pd.DataFrame, b) -> dict:
    mh, ma = _mults(d, b)
    ll, br = [], []
    for k, r in enumerate(d.itertuples(index=False)):
        ph, pd_, pa, po = _probs(r.lh * mh[k], r.la * ma[k], r.rho)
        o = 0 if r.hg > r.ag else 1 if r.hg == r.ag else 2
        ll.append(-math.log(max((ph, pd_, pa)[o], 1e-9)))
        br.append((po - (r.hg + r.ag > 2.5)) ** 2)
    return {"n": len(d), "logloss_1x2": float(np.mean(ll)), "brier_o25": float(np.mean(br)),
            "goals_ll_per_match": _goal_ll(d, b) / max(len(d), 1)}


def analyse(df: pd.DataFrame, test_from: int) -> dict:
    tr, te = df[df["season"] < test_from], df[df["season"] >= test_from]
    res = optimize.minimize(lambda b: -_goal_ll(tr, b), x0=[0.0, 0.0, 0.0], method="Nelder-Mead")
    b = [float(x) for x in res.x]
    base, adj = score(te, [0, 0, 0]), score(te, b)
    # cuánto cambia el pronóstico en los partidos con más bajas
    big = te[(te["h_x_att"] > 0.15) | (te["a_x_att"] > 0.15) | (te["h_x_gk"] > 0.5) | (te["a_x_gk"] > 0.5)]
    return {"coef": {"ataque_que_falta": b[0], "defensa_que_falta": b[1], "portero_suplente": b[2]},
            "train_n": len(tr), "test": {"base": base, "con_alineacion": adj},
            "gain": {k: adj[k] - base[k] for k in ("logloss_1x2", "brier_o25", "goals_ll_per_match")},
            "big_changes": {"n": len(big), "base": score(big, [0, 0, 0]) if len(big) else None,
                            "con_alineacion": score(big, b) if len(big) else None},
            "feature_means": {c: float(df[c].mean()) for c in df.columns if c.startswith(("h_x", "a_x"))}}


def run() -> dict:
    from .pipeline import history
    cur = config.season_start_year(dt.date.today())
    seasons = list(range(cur - 3, cur + 1))
    params = load_params()
    out = {"seasons": seasons, "test_from": cur - 1}
    frames = []
    for lg in config.LEAGUES:
        h = history(lg, download=True)
        df = collect(lg, h, seasons, params)
        log.info("Alineaciones %s: %d partidos con alineación y modelo", lg, len(df))
        out[lg] = analyse(df, cur - 1)
        frames.append(df)
        log.info("Estudio alineaciones %s: %s", lg, json.dumps(out[lg], ensure_ascii=False))
    out["ALL"] = analyse(pd.concat(frames, ignore_index=True), cur - 1)
    log.info("Estudio alineaciones ALL: %s", json.dumps(out["ALL"], ensure_ascii=False))
    return out
