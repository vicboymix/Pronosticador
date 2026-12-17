"""Estudio: ¿hay equipos que rinden distinto de lo esperado según el nivel del rival?

Simula semana a semana sin mirar el futuro (como el backtest). Para cada equipo y partido guarda lo que el modelo
esperaba (goles, remates a puerta, córners...) y la fuerza del rival en ese momento. Después comprueba:

1. Sesgo general: ¿el modelo se equivoca de forma sistemática contra rivales fuertes o débiles?
2. Efecto por equipo: si a cada equipo se le añade su propia pendiente (rinde más contra débiles / menos contra
   fuertes) aprendida SOLO con sus partidos anteriores, ¿mejora la predicción de los partidos siguientes?
3. Persistencia: ¿la pendiente de un equipo en la primera mitad de temporada se parece a la de la segunda?
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math

import numpy as np
import pandas as pd

from . import config
from .forecast import LeagueModels, load_params

log = logging.getLogger(__name__)
MARKETS = {"goals": ("hg", "ag"), "sot": ("hst", "ast"), "shots": ("hs", "as_"), "corners": ("hc", "ac"),
           "cards": ("hk", "ak")}


def collect(hist: pd.DataFrame, seasons: list[int], params: dict) -> pd.DataFrame:
    test = hist[hist["season"].isin(seasons)].copy()
    test["date"] = pd.to_datetime(test["date"])
    cur, end = test["date"].min().normalize(), test["date"].max() + pd.Timedelta(days=1)
    rows = []
    while cur < end:
        nxt = cur + pd.Timedelta(days=7)
        chunk = test[(test["date"] >= cur) & (test["date"] < nxt)]
        if len(chunk):
            try:
                lm = LeagueModels(hist, cur.date(), params)
            except ValueError:
                cur = nxt
                continue
            p = lm.goals.params
            rating = {t: p["att"][t] - p["dfn"][t] for t in p["att"]}
            pa, pd_ = lm.goals.prior_new
            in_season = set(chunk["home"]) | set(chunk["away"])
            mean_r = np.mean([rating.get(t, pa - pd_) for t in in_season])
            for r in chunk.itertuples(index=False):
                pay = lm.forecast(r.home, r.away, None, None)
                exp = {"goals": (pay["goals"]["xg_home"], pay["goals"]["xg_away"])}
                for k, key in (("sot", "sot"), ("shots", "shots"), ("corners", "corners"), ("cards", "cards")):
                    if pay.get(key):
                        exp[k] = (pay[key]["mean_home"], pay[key]["mean_away"])
                rh, ra = rating.get(r.home, pa - pd_) - mean_r, rating.get(r.away, pa - pd_) - mean_r
                for side, team, opp_r, own_r in ((0, r.home, ra, rh), (1, r.away, rh, ra)):
                    for mk, (ch, ca) in MARKETS.items():
                        if mk not in exp:
                            continue
                        y = getattr(r, ca if side else ch, None)
                        if y is None or pd.isna(y):
                            continue
                        rows.append({"date": r.date, "season": r.season, "team": team, "home": side == 0,
                                     "market": mk, "y": float(y), "e": float(exp[mk][side]),
                                     "x": float(opp_r), "own": float(own_r)})
        cur = nxt
    return pd.DataFrame(rows)


def _ll(y, m):
    m = np.clip(m, 1e-6, None)
    return y * np.log(m) - m   # log-verosimilitud de Poisson sin la constante


def analyse(df: pd.DataFrame) -> dict:
    out = {}
    for mk, d in df.groupby("market"):
        d = d.sort_values("date").reset_index(drop=True)
        sd = float(d["x"].std())
        # 1) sesgo general por terciles de fuerza del rival
        q = d["x"].quantile([1 / 3, 2 / 3]).values
        band = np.where(d["x"] <= q[0], "débil", np.where(d["x"] >= q[1], "fuerte", "medio"))
        bias = {b: round(float(d.loc[band == b, "y"].sum() / d.loc[band == b, "e"].sum()), 3)
                for b in ("débil", "medio", "fuerte")}
        # 2) pendiente propia de cada equipo aprendida solo con el pasado (con encogimiento k)
        base_ll = _ll(d["y"].values, d["e"].values)
        res = {}
        for k in (3, 10, 30, 100):
            num: dict = {}
            den: dict = {}
            gnum = gden = 0.0
            adj = np.empty(len(d))
            for i, r in enumerate(d.itertuples(index=False)):
                key = (r.team, r.season)
                b_team = num.get(key, 0.0) / (den.get(key, 0.0) + k)
                b_glob = gnum / (gden + k)
                adj[i] = r.e * math.exp(max(-1.0, min(1.0, (b_team + b_glob) * r.x)))
                # actualizar después de usarlo (no mira el futuro)
                g = r.x * (r.y - r.e)
                h = r.x * r.x * r.e
                num[key] = num.get(key, 0.0) + g
                den[key] = den.get(key, 0.0) + h
                gnum += g
                gden += h
            gain = float(np.mean(_ll(d["y"].values, adj) - base_ll))
            mae_b = float(np.mean(np.abs(d["y"] - d["e"])))
            mae_a = float(np.mean(np.abs(d["y"].values - adj)))
            res[str(k)] = {"loglik_gain_per_obs": round(gain, 5), "mae_base": round(mae_b, 4),
                           "mae_adj": round(mae_a, 4), "mae_change_pct": round(100 * (mae_a / mae_b - 1), 2)}
        # 3) persistencia: pendiente por equipo en 1ª vs 2ª mitad de temporada
        cors = []
        for s, ds in d.groupby("season"):
            mid = ds["date"].sort_values().iloc[len(ds) // 2]
            sl = {}
            for half, dh in (("a", ds[ds["date"] < mid]), ("b", ds[ds["date"] >= mid])):
                for t, dt_ in dh.groupby("team"):
                    den_ = float((dt_["x"] ** 2 * dt_["e"]).sum())
                    if den_ > 0 and len(dt_) >= 6:
                        sl.setdefault(t, {})[half] = float((dt_["x"] * (dt_["y"] - dt_["e"])).sum()) / den_
            pairs = [(v["a"], v["b"]) for v in sl.values() if "a" in v and "b" in v]
            if len(pairs) >= 8:
                a, b = np.array(pairs).T
                cors.append(float(np.corrcoef(a, b)[0, 1]))
        # equipos con la pendiente más extrema en toda la muestra (solo descriptivo)
        tm = []
        for t, dt_ in d.groupby("team"):
            den_ = float((dt_["x"] ** 2 * dt_["e"]).sum())
            if len(dt_) >= 40 and den_ > 0:
                weak = dt_[dt_["x"] < 0]
                strong = dt_[dt_["x"] > 0]
                tm.append({"team": t, "n": len(dt_),
                           "vs_weak": round(float(weak["y"].sum() / weak["e"].sum()), 3) if len(weak) else None,
                           "vs_strong": round(float(strong["y"].sum() / strong["e"].sum()), 3) if len(strong) else None})
        tm = [x for x in tm if x["vs_weak"] and x["vs_strong"]]
        tm.sort(key=lambda x: x["vs_weak"] - x["vs_strong"])
        out[mk] = {"n": len(d), "rival_sd": round(sd, 3), "actual_vs_expected_by_rival": bias,
                   "team_slope_test": res, "half_season_slope_corr": [round(c, 3) for c in cors],
                   "half_season_slope_corr_mean": round(float(np.mean(cors)), 3) if cors else None,
                   "most_extreme_teams": tm[:3] + tm[-3:]}
    return out


def run(n_seasons: int = 3) -> dict:
    from .pipeline import history
    cur = config.season_start_year(dt.date.today())
    seasons = list(range(cur - n_seasons, cur + 1))
    params = load_params()
    out = {"seasons": seasons}
    for lg in config.LEAGUES:
        h = history(lg, download=True)
        df = collect(h, seasons, params)
        out[lg] = analyse(df)
        log.info("Estudio rivales %s: %s", lg, json.dumps(out[lg], ensure_ascii=False))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out
