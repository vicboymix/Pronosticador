"""Estudio de mejoras medibles sin esperar a jornadas nuevas (solo lectura: no cambia nada).

Todo se mide semana a semana sin mirar el futuro, como el backtest:

1. Ajuste del modelo de goles con una rejilla más amplia (decaimiento, peso de goles, encogimiento).
2. xG de Highlightly: cobertura real y efecto (solo hay xG en la temporada actual).
3. Cansancio: días de descanso contando copas y Europa (calendario de ESPN) y si la penalización actual ayuda.
4. Recién ascendidos: punto de partida de ataque y defensa.
5. Córners y tarjetas frente a referencias simples (media de la liga, media de la liga + árbitro).

Uso: python -m pronosticador mejoras
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats

from . import config, names
from .evaluation import outcome_1x2
from .forecast import CARD_LINES, CORNER_LINES, load_params
from .models import CountModel, GoalsModel

log = logging.getLogger(__name__)
HISTS: dict[str, pd.DataFrame] = {}
WORKERS = max(1, (os.cpu_count() or 2))


# ------------------------------------------------------------------ utilidades

def _weeks(test: pd.DataFrame, step: int):
    cur, end = test["date"].min().normalize(), test["date"].max() + pd.Timedelta(days=1)
    while cur < end:
        nxt = cur + pd.Timedelta(days=step)
        chunk = test[(test["date"] >= cur) & (test["date"] < nxt)]
        if len(chunk):
            yield cur, chunk
        cur = nxt


def _test(hist, seasons):
    t = hist[hist["season"].isin(seasons)].copy()
    t["date"] = pd.to_datetime(t["date"])
    return t


def _goal_scores(m: np.ndarray, hg: int, ag: int) -> tuple[float, float]:
    """(log-loss 1X2, log-loss del marcador exacto)."""
    i, j = np.indices(m.shape)
    p = [m[i > j].sum(), np.trace(m), m[i < j].sum()]
    o = outcome_1x2(hg, ag)
    ll = -math.log(max(p[o], 1e-9))
    hg_, ag_ = min(hg, m.shape[0] - 1), min(ag, m.shape[1] - 1)
    return ll, -math.log(max(float(m[hg_, ag_]), 1e-9))


def _wf_goals(hist, seasons, params, step, prior_new=None, mults=None, rest=None):
    """Walk-forward solo de goles. mults: {variante: f(rest_h, rest_a) -> (mh, ma)}.
    Devuelve filas con log-loss 1X2 y de marcador por variante."""
    out = []
    test = _test(hist, seasons)
    for cur, chunk in _weeks(test, step):
        gm = GoalsModel(xi=params["xi"], w_goals=params["w_goals"], ridge=params["ridge"],
                        use_xg=params.get("use_xg", True))
        if prior_new is not None:
            gm.prior_new = prior_new
        try:
            gm.fit(hist, cur.date(), config.season_start_year)
        except ValueError:
            continue
        new = set(gm.params.get("new", []))
        for r in chunk.itertuples(index=False):
            row = {"season": int(r.season), "new": r.home in new or r.away in new}
            variants = mults or {"base": None}
            for name, f in variants.items():
                mh, ma = (1.0, 1.0)
                if f is not None:
                    rh, ra = (rest or {}).get((r.date, r.home), None), (rest or {}).get((r.date, r.away), None)
                    mh, ma = f(rh, ra)
                ll, sl = _goal_scores(gm.score_matrix(r.home, r.away, mh, ma), int(r.hg), int(r.ag))
                row[f"ll_{name}"], row[f"sl_{name}"] = ll, sl
            if rest is not None:
                row["rest_h"] = rest.get((r.date, r.home))
                row["rest_a"] = rest.get((r.date, r.away))
                lh, la = gm.rates(r.home, r.away)
                row.update({"eh": lh, "ea": la, "hg": int(r.hg), "ag": int(r.ag)})
            out.append(row)
    return out


def _mean(rows, key, sel=None):
    v = [r[key] for r in rows if key in r and (sel is None or sel(r))]
    return (round(float(np.mean(v)), 5), len(v)) if v else (None, 0)


# ------------------------------------------------------------------ 1) rejilla

def _grid_job(args):
    params, train, test_cur = args
    res = {**{k: params[k] for k in ("xi", "w_goals", "ridge")}}
    for label, seasons, step in (("train", train, 14), ("current", test_cur, 7)):
        rows = []
        for lg, h in HISTS.items():
            rows += _wf_goals(h, seasons, params, step)
        res[f"ll_{label}"], res[f"n_{label}"] = _mean(rows, "ll_base")
        res[f"sl_{label}"] = _mean(rows, "sl_base")[0]
    return res


def grid(cur: int, base: dict) -> dict:
    combos = []
    for xi in (0.003, 0.0045, 0.006, 0.008, 0.011):
        for w in (0.3, 0.5, 0.7, 1.0):
            for rg in (0.1, 0.25, 0.5, 1.0):
                combos.append({**base, "xi": xi, "w_goals": w, "ridge": rg, "use_xg": False})
    t0 = time.time()
    with ProcessPoolExecutor(WORKERS) as ex:
        res = list(ex.map(_grid_job, [(c, [cur - 2, cur - 1], [cur]) for c in combos]))
    log.info("rejilla: %d combinaciones en %.0f s", len(res), time.time() - t0)
    res.sort(key=lambda r: r["ll_train"])
    cur_p = next((r for r in res if r["xi"] == base["xi"] and r["w_goals"] == base["w_goals"]
                  and r["ridge"] == base["ridge"]), None)
    return {"best": res[0], "current_params": cur_p, "top10": res[:10], "all": res}


# ------------------------------------------------------------------ 2) xG

def xg_check(cur: int, params: dict) -> dict:
    out = {}
    for lg, h in HISTS.items():
        t = h[h["season"] == cur]
        cov = float(t["hxg"].notna().mean()) if "hxg" in t and len(t) else 0.0
        past_cov = float(h[h["season"] < cur]["hxg"].notna().mean()) if "hxg" in h else 0.0
        r = {"coverage_current": round(cov, 3), "coverage_past": round(past_cov, 3), "n_current": int(len(t))}
        if cov > 0:
            for ux in (True, False):
                rows = _wf_goals(h, [cur], {**params, "use_xg": ux}, 7)
                r[f"ll_{'xg' if ux else 'sin_xg'}"] = _mean(rows, "ll_base")[0]
                r[f"sl_{'xg' if ux else 'sin_xg'}"] = _mean(rows, "sl_base")[0]
        out[lg] = r
    return out


# ------------------------------------------------------------------ 3) cansancio

ESPN_SLUGS = {"esp.copa_del_rey", "esp.super_cup", "eng.fa", "eng.league_cup", "eng.charity", "uefa.europa",
              "uefa.europa.conf", "uefa.champions"}


def _espn_season(slug: str, season: int) -> list | None:
    from . import othercomps
    p = config.RAW_DIR / "espn_hist" / f"{slug}_{season}.json"
    if p.exists():
        return json.loads(p.read_text())
    start = dt.date(season, 7, 15)
    end = min(dt.date(season + 1, 6, 5), dt.date.today())
    evs = othercomps.fetch(slug, start, end)
    if evs is not None and season < config.season_start_year(dt.date.today()):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(evs))
    return evs


def rest_days(hist: pd.DataFrame, seasons: list[int]) -> tuple[dict, dict]:
    known = set(hist["home"]) | set(hist["away"])
    games: dict[str, set] = {}
    for r in hist[["date", "home", "away"]].itertuples(index=False):
        d = pd.Timestamp(r.date).normalize()
        games.setdefault(r.home, set()).add(d)
        games.setdefault(r.away, set()).add(d)
    found = {}
    for slug in sorted(ESPN_SLUGS):
        n = 0
        for s in seasons:
            evs = _espn_season(slug, s) or []
            for e in evs:
                d = pd.Timestamp(e["utc"][:10])
                for name, short in (e["home"], e["away"]):
                    t = names.match_known(name, short, known)
                    if t:
                        games.setdefault(t, set()).add(d)
                        n += 1
            time.sleep(0.2)
        found[slug] = n
    rest = {}
    srt = {t: sorted(v) for t, v in games.items()}
    for r in _test(hist, seasons).itertuples(index=False):
        d = pd.Timestamp(r.date).normalize()
        for t in (r.home, r.away):
            prev = [g for g in srt.get(t, []) if g < d]
            rest[(r.date, t)] = int((d - prev[-1]).days) if prev else None
    return rest, found


def _fat(per_day, floor, thr=4):
    def f(r):
        return 1.0 if r is None else max(floor, 1 - per_day * max(0, thr - r))
    return lambda rh, ra: (f(rh), f(ra))


FATIGUE_VARIANTS = {"sin": None, "actual_2pc": _fat(0.02, 0.94), "fuerte_4pc": _fat(0.04, 0.88),
                    "suave_1pc": _fat(0.01, 0.97)}


def fatigue_study(seasons: list[int], params: dict) -> dict:
    out = {}
    for lg, h in HISTS.items():
        rest, found = rest_days(h, seasons)
        rows = _wf_goals(h, seasons, params, 7, mults=FATIGUE_VARIANTS, rest=rest)
        res = {"espn_games_matched": found, "n": len(rows)}
        short = lambda r: (r["rest_h"] is not None and r["rest_h"] < 4) or (r["rest_a"] is not None and r["rest_a"] < 4)
        for v in FATIGUE_VARIANTS:
            res[v] = {"ll_all": _mean(rows, f"ll_{v}")[0], "sl_all": _mean(rows, f"sl_{v}")[0],
                      "ll_short_rest": _mean(rows, f"ll_{v}", short)[0], "sl_short_rest": _mean(rows, f"sl_{v}", short)[0]}
        res["n_short_rest"] = sum(1 for r in rows if short(r))
        # goles reales / esperados (sin penalización) según días de descanso del equipo
        buckets = {"<=2": (0, 2), "3": (3, 3), "4": (4, 4), "5-6": (5, 6), "7+": (7, 999)}
        ratio = {}
        for b, (lo, hi) in buckets.items():
            y = e = 0.0
            n = 0
            for r in rows:
                for side in ("h", "a"):
                    rr = r[f"rest_{side}"]
                    if rr is not None and lo <= rr <= hi:
                        y += r["hg" if side == "h" else "ag"]
                        e += r["eh" if side == "h" else "ea"]
                        n += 1
            ratio[b] = {"n": n, "goals_vs_expected": round(y / e, 3) if e else None}
        res["goals_vs_expected_by_rest"] = ratio
        out[lg] = res
    return out


# ------------------------------------------------------------------ 4) ascendidos

def _prior_job(args):
    params, seasons, prior = args
    rows = []
    for lg, h in HISTS.items():
        rows += _wf_goals(h, seasons, params, 7, prior_new=prior)
    return {"att": prior[0], "def": prior[1],
            "ll_new": _mean(rows, "ll_base", lambda r: r["new"])[0],
            "sl_new": _mean(rows, "sl_base", lambda r: r["new"])[0],
            "n_new": _mean(rows, "ll_base", lambda r: r["new"])[1],
            "ll_all": _mean(rows, "ll_base")[0]}


def promoted_study(seasons: list[int], params: dict) -> dict:
    priors = [(a, d) for a in (0.0, -0.1, -0.2, -0.3, -0.4) for d in (0.0, 0.1, 0.15, 0.2, 0.3)]
    with ProcessPoolExecutor(WORKERS) as ex:
        res = list(ex.map(_prior_job, [(params, seasons, p) for p in priors]))
    res.sort(key=lambda r: r["ll_new"])
    cur = next(r for r in res if r["att"] == -0.2 and r["def"] == 0.15)
    return {"best": res[0], "current": cur, "all": res}


# ------------------------------------------------------------------ 5) córners y tarjetas

def _nb_dist(mean, var, kmax=40):
    k = np.arange(kmax + 1)
    if var <= mean * 1.001:
        pm = stats.poisson.pmf(k, mean)
    else:
        r = mean * mean / (var - mean)
        pm = stats.nbinom.pmf(k, r, r / (r + mean))
    return pm / pm.sum()


def _score_dist(dist, y, lines):
    k = np.arange(len(dist))
    br = float(np.mean([(dist[k > ln].sum() - (y > ln)) ** 2 for ln in lines]))
    mean = float((k * dist).sum())
    return br, -math.log(max(float(dist[min(int(y), len(dist) - 1)]), 1e-9)), abs(mean - y)


def _counts_job(args):
    lg, seasons, params = args
    h = HISTS[lg]
    out = {"corners": [], "cards": []}
    test = _test(h, seasons)
    dates = pd.to_datetime(h["date"])
    for cur, chunk in _weeks(test, 7):
        past = h[(dates < cur) & (dates >= cur - pd.Timedelta(days=365))]
        for mk, (hc, ac, lines, use_ref) in {"corners": ("hc", "ac", CORNER_LINES, False),
                                              "cards": ("hk", "ak", CARD_LINES, True)}.items():
            p = past.dropna(subset=[hc, ac])
            if len(p) < 100:
                continue
            try:
                cm = CountModel(hc, ac, xi=params["xi"], use_referee=use_ref).fit(h, cur.date())
            except ValueError:
                continue
            tot = (p[hc] + p[ac]).to_numpy(float)
            lm, lv = float(tot.mean()), float(tot.var())
            base = _nb_dist(lm, lv)
            ref_mean = {}
            if use_ref:
                pr = p.dropna(subset=["ref_key"])
                for rk, g in pr.groupby("ref_key"):
                    n = len(g)
                    ref_mean[rk] = (float((g[hc] + g[ac]).sum()) + 10 * lm) / (n + 10)   # encogido a la liga
            for r in chunk.itertuples(index=False):
                y = getattr(r, hc, None), getattr(r, ac, None)
                if y[0] is None or y[1] is None or pd.isna(y[0]) or pd.isna(y[1]):
                    continue
                y = float(y[0] + y[1])
                ref = r.ref_key if isinstance(getattr(r, "ref_key", None), str) else None
                known_ref = ref if use_ref and ref in cm.params["ref"] else None
                mh, ma = cm.means(r.home, r.away, known_ref)
                row = {"model": _score_dist(cm.total_dist(mh + ma), y, lines), "liga": _score_dist(base, y, lines)}
                if use_ref:
                    m2 = ref_mean.get(ref, lm)
                    row["liga_arbitro"] = _score_dist(_nb_dist(m2, lv * m2 / lm), y, lines)
                    row["has_ref"] = ref is not None
                out[mk].append(row)
    return lg, out


def counts_study(seasons: list[int], params: dict) -> dict:
    with ProcessPoolExecutor(WORKERS) as ex:
        res = dict(ex.map(_counts_job, [(lg, seasons, params) for lg in HISTS]))
    out = {}
    for lg, d in res.items():
        out[lg] = {}
        for mk, rows in d.items():
            if not rows:
                continue
            o = {"n": len(rows)}
            for m in rows[0]:
                if m == "has_ref":
                    continue
                arr = np.array([r[m] for r in rows])
                o[m] = {"brier_lineas": round(float(arr[:, 0].mean()), 5), "logloss_total": round(float(arr[:, 1].mean()), 5),
                        "mae": round(float(arr[:, 2].mean()), 4)}
            out[lg][mk] = o
    return out


# ------------------------------------------------------------------ principal

def run(parts: str = "all") -> dict:
    from .pipeline import history
    cur = config.season_start_year(dt.date.today())
    seasons = list(range(cur - 3, cur + 1))
    for lg in config.LEAGUES:
        HISTS[lg] = history(lg, download=True)
    base = load_params()
    out = {"seasons": seasons, "params_actuales": base, "workers": WORKERS}
    want = set(parts.split(",")) if parts != "all" else {"grid", "xg", "fatigue", "promoted", "counts"}
    best = dict(base)
    t = time.time()
    if "grid" in want:
        g = grid(cur, base)
        out["grid"] = {k: v for k, v in g.items() if k != "all"}
        print("RESULTADO grid", json.dumps(g, ensure_ascii=False), flush=True)
        best = {**base, **{k: g["best"][k] for k in ("xi", "w_goals", "ridge")}}
        out["params_mejores"] = best
    log.info("t=%.0f", time.time() - t)
    if "xg" in want:
        out["xg"] = xg_check(cur, best)
        print("RESULTADO xg", json.dumps(out["xg"], ensure_ascii=False), flush=True)
    if "fatigue" in want:
        out["fatigue"] = fatigue_study(seasons, best)
        print("RESULTADO fatigue", json.dumps(out["fatigue"], ensure_ascii=False), flush=True)
    log.info("t=%.0f", time.time() - t)
    if "promoted" in want:
        out["promoted"] = promoted_study(seasons, best)
        print("RESULTADO promoted", json.dumps(out["promoted"], ensure_ascii=False), flush=True)
    log.info("t=%.0f", time.time() - t)
    if "counts" in want:
        out["counts"] = counts_study(seasons, best)
        print("RESULTADO counts", json.dumps(out["counts"], ensure_ascii=False), flush=True)
    log.info("t=%.0f", time.time() - t)
    print("RESULTADO final", json.dumps(out, ensure_ascii=False), flush=True)
    return out
