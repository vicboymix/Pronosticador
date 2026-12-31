"""Métricas, backtest, ajuste de hiperparámetros y calibración."""
from __future__ import annotations

import datetime as dt
import json
import logging
import math

import numpy as np
import pandas as pd
from scipy import optimize

from . import config
from .forecast import DEFAULT_PARAMS, LeagueModels, _logit

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- métricas

def outcome_1x2(hg, ag) -> int:
    return 0 if hg > ag else (1 if hg == ag else 2)


def rps(p, o) -> float:
    e = np.zeros(3)
    e[o] = 1
    cp, ce = np.cumsum(p), np.cumsum(e)
    return float(np.sum((cp[:2] - ce[:2]) ** 2) / 2)


def market_probs(c_h, c_d, c_a):
    try:
        inv = np.array([1 / c_h, 1 / c_d, 1 / c_a], dtype=float)
    except (TypeError, ZeroDivisionError):
        return None
    if not np.all(np.isfinite(inv)) or np.any(inv <= 0):
        return None
    return inv / inv.sum()


def expected_score(goals: dict) -> dict | None:
    """Resultado esperado: el marcador más probable dentro del resultado 1X2 más probable.

    El marcador más probable a secas casi siempre es 1-1 (con 1-2 goles esperados por equipo gana a 1-0, 0-1 y 2-1),
    aunque el modelo dé favorito a uno. Este es coherente con el 1X2 y reparte los marcadores como en la realidad.
    """
    ts = goals.get("top_scores") or []
    if not ts:
        return None
    ps = [goals["p_home"], goals["p_draw"], goals["p_away"]]
    best = ps.index(max(ps))
    for s in ts:
        a, b = map(int, s["score"].split("-"))
        if (0 if a > b else 1 if a == b else 2) == best:
            return s
    return ts[0]


def match_metrics(pred: dict, res: dict) -> dict:
    """Compara un pronóstico (payload) con el resultado real."""
    g = pred["goals"]
    p = np.array([g["p_home"], g["p_draw"], g["p_away"]])
    o = outcome_1x2(res["hg"], res["ag"])
    m = {
        "outcome": ["1", "X", "2"][o],
        "pick": ["1", "X", "2"][int(np.argmax(p))],
        "hit_1x2": int(np.argmax(p) == o),
        "logloss_1x2": float(-math.log(max(p[o], 1e-9))),
        "brier_1x2": float(np.sum((p - np.eye(3)[o]) ** 2)),
        "rps": rps(p, o),
        "p_outcome": float(p[o]),
    }
    tot = res["hg"] + res["ag"]
    y = int(tot > 2.5)
    m["over25"] = y
    m["brier_o25"] = float((g["over_2.5"] - y) ** 2)
    m["hit_o25"] = int((g["over_2.5"] > 0.5) == bool(y))
    yb = int(res["hg"] > 0 and res["ag"] > 0)
    m["brier_btts"] = float((g["btts"] - yb) ** 2)
    m["hit_btts"] = int((g["btts"] > 0.5) == bool(yb))
    top = g["top_scores"][0]["score"] if g.get("top_scores") else None
    m["hit_score"] = int(top == f"{res['hg']}-{res['ag']}")
    exp = expected_score(g)
    if exp is not None:
        m["hit_score_pick"] = int(exp["score"] == f"{res['hg']}-{res['ag']}")
    mk = market_probs(res.get("c_h"), res.get("c_d"), res.get("c_a"))
    if mk is not None:
        m["mkt_logloss_1x2"] = float(-math.log(max(mk[o], 1e-9)))
        m["mkt_rps"] = rps(mk, o)
        m["mkt_hit_1x2"] = int(np.argmax(mk) == o)
    if res.get("c_o25") and res.get("c_u25"):
        q = (1 / res["c_o25"]) / (1 / res["c_o25"] + 1 / res["c_u25"])
        m["mkt_brier_o25"] = float((q - y) ** 2)
    if "corners" in pred and res.get("hc") is not None and not _nan(res.get("hc")):
        ct = res["hc"] + res["ac"]
        m["corners_total"] = int(ct)
        m["corners_err"] = float(pred["corners"]["mean"] - ct)
        m["brier_c95"] = float((pred["corners"]["over_9.5"] - int(ct > 9.5)) ** 2)
        m["hit_c95"] = int((pred["corners"]["over_9.5"] > 0.5) == (ct > 9.5))
    if "cards" in pred and res.get("hk") is not None and not _nan(res.get("hk")):
        kt = res["hk"] + res["ak"]
        m["cards_total"] = int(kt)
        m["cards_err"] = float(pred["cards"]["mean"] - kt)
        m["brier_k45"] = float((pred["cards"]["over_4.5"] - int(kt > 4.5)) ** 2)
        m["hit_k45"] = int((pred["cards"]["over_4.5"] > 0.5) == (kt > 4.5))
    def _ok(*ks):
        return all(res.get(k) is not None and not _nan(res.get(k)) for k in ks)
    if "first_half" in pred and _ok("hthg", "htag"):
        t = res["hthg"] + res["htag"]
        m["fh_total"] = int(t)
        m["fh_err"] = float(pred["first_half"]["mean"] - t)
        m["hit_fh05"] = int((pred["first_half"]["over_0.5"] > 0.5) == (t > 0.5))
        m["hit_fh15"] = int((pred["first_half"]["over_1.5"] > 0.5) == (t > 1.5))
    if "shots" in pred and _ok("hs", "as_"):
        m["shots_err"] = float(pred["shots"]["mean"] - (res["hs"] + res["as_"]))
    if "sot" in pred and _ok("hst", "ast"):
        m["sot_err"] = float(pred["sot"]["mean"] - (res["hst"] + res["ast"]))
        if _ok("hg", "ag") and "saves" in pred:
            sv = max(res["hst"] - res["hg"], 0) + max(res["ast"] - res["ag"], 0)
            m["saves_err"] = float(pred["saves"]["mean"] - sv)
    if "red" in pred and res.get("hr") is not None and not _nan(res.get("hr")):
        yr = int(res["hr"] + res["ar"] > 0)
        m["red"] = yr
        m["brier_red"] = float((pred["red"]["p_any"] - yr) ** 2)
    return m


def _nan(x) -> bool:
    try:
        return x is None or (isinstance(x, float) and math.isnan(x))
    except TypeError:
        return False


def summarize(rows: list[dict]) -> dict:
    """Agrega métricas por partido."""
    if not rows:
        return {"n": 0}
    df = pd.DataFrame(rows)
    out = {"n": int(len(df))}
    for c in df.columns:
        if df[c].dtype.kind in "fi" and c not in ("over25", "red", "corners_total", "cards_total", "fh_total"):
            out[c] = float(df[c].mean())
            out[c + "_n"] = int(df[c].notna().sum())
    if "corners_err" in df:
        out["corners_mae"] = float(df["corners_err"].abs().mean())
    for k in ("cards", "fh", "shots", "sot", "saves"):
        if f"{k}_err" in df:
            out[f"{k}_mae"] = float(df[f"{k}_err"].abs().mean())
    return out


def calibration_table(probs, ys, bins=10) -> list[dict]:
    probs, ys = np.asarray(probs, float), np.asarray(ys, float)
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = (probs >= lo) & (probs < hi if hi < 1 else probs <= hi)
        if sel.sum() >= 5:
            out.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": int(sel.sum()),
                        "pred": float(probs[sel].mean()), "obs": float(ys[sel].mean())})
    return out


# ---------------------------------------------------------------- backtest

def result_dict(row) -> dict:
    keys = ["hg", "ag", "hc", "ac", "hk", "ak", "hr", "ar", "hs", "as_", "hst", "ast", "hthg", "htag",
            "hxg", "axg", "c_h", "c_d", "c_a", "c_o25", "c_u25",
            "m_h", "m_d", "m_a", "m_o25", "m_u25", "o_h", "o_d", "o_a", "a_o25", "a_u25",
            "mc_h", "mc_d", "mc_a", "mc_o25", "mc_u25"]
    out = {}
    for k in keys:
        v = row.get(k) if isinstance(row, dict) else getattr(row, k, None)
        if v is not None and isinstance(v, (float, np.floating)) and math.isnan(v):
            v = None
        if v is not None and k in ("hg", "ag", "hc", "ac", "hk", "ak", "hr", "ar", "hs", "as_", "hst", "ast",
                                   "hthg", "htag"):
            v = int(v)
        out[k] = v if v is None else (float(v) if k[:2] in ("c_", "m_", "o_", "a_") or k[:3] == "mc_" or k.endswith("xg") else v)
    return out


def walk_forward(hist: pd.DataFrame, seasons: list[int], params: dict | None = None,
                 step_days: int = 7, goals_only: bool = False, calib: dict | None = None):
    """Simula el pronóstico semana a semana sin mirar el futuro. Devuelve lista de (fila, payload)."""
    params = params or DEFAULT_PARAMS
    out = []
    test = hist[hist["season"].isin(seasons)].copy()
    test["date"] = pd.to_datetime(test["date"])
    if test.empty:
        return out
    start = test["date"].min().normalize()
    end = test["date"].max() + pd.Timedelta(days=1)
    cur = start
    while cur < end:
        nxt = cur + pd.Timedelta(days=step_days)
        chunk = test[(test["date"] >= cur) & (test["date"] < nxt)]
        if len(chunk):
            try:
                lm = _fit(hist, cur.date(), params, goals_only)
            except ValueError as e:
                log.info("Salto %s: %s", cur.date(), e)
                cur = nxt
                continue
            for r in chunk.itertuples(index=False):
                ref = r.ref_key if isinstance(r.ref_key, str) else None
                if goals_only:
                    from .models import goal_markets
                    pay = {"goals": goal_markets(lm.goals.score_matrix(r.home, r.away))}
                else:
                    pay = lm.forecast(r.home, r.away, ref, calib, date=r.date.date())
                out.append((r, pay))
        cur = nxt
    return out


class _GoalsOnly:
    def __init__(self, hist, ref, params):
        from .models import GoalsModel
        self.goals = GoalsModel(xi=params["xi"], w_goals=params["w_goals"], ridge=params["ridge"],
                                use_xg=params.get("use_xg", True))
        self.goals.fit(hist, ref, config.season_start_year)


def _fit(hist, ref, params, goals_only):
    return _GoalsOnly(hist, ref, params) if goals_only else LeagueModels(hist, ref, params)


MIN_GAIN = 0.0005   # mejora mínima de log-loss para cambiar algo (la misma regla que la recalibración)


def tune(hists: dict[str, pd.DataFrame], seasons: list[int], current: dict | None = None) -> dict:
    """Búsqueda en rejilla de decaimiento temporal, peso de goles y encogimiento (log-loss 1X2).

    Solo se cambian los parámetros actuales si la mejor combinación los mejora en más de MIN_GAIN.
    (Rejilla ampliada en la versión 1.4; el xG no se compara aquí porque solo hay xG en la temporada actual.)"""
    grid = [(xi, w, rg) for xi in (0.003, 0.0045, 0.006, 0.008) for w in (1.0, 0.7, 0.5, 0.3)
            for rg in (0.1, 0.25, 0.5, 1.0)]
    current = {**DEFAULT_PARAMS, **(current or {})}
    best, best_ll, results, cur_ll = None, 1e9, [], None
    for xi, w, rg in grid:
        params = {**current, "xi": xi, "w_goals": w, "ridge": rg}
        lls = []
        for lg, h in hists.items():
            for r, pay in walk_forward(h, seasons, params, step_days=14, goals_only=True):
                o = outcome_1x2(r.hg, r.ag)
                g = pay["goals"]
                lls.append(-math.log(max([g["p_home"], g["p_draw"], g["p_away"]][o], 1e-9)))
        ll = float(np.mean(lls)) if lls else 9
        results.append({"xi": xi, "w_goals": w, "ridge": rg, "logloss": ll, "n": len(lls)})
        log.info("tune xi=%s w=%s ridge=%s -> %.4f (%d)", xi, w, rg, ll, len(lls))
        if (xi, w, rg) == (current["xi"], current["w_goals"], current["ridge"]):
            cur_ll = ll
        if ll < best_ll:
            best, best_ll = params, ll
    if cur_ll is not None and best_ll > cur_ll - MIN_GAIN:
        best = current
    return {"goals": best, "grid": results, "tuned_on": seasons,
            "tuned_at": dt.date.today().isoformat()}


# ---------------------------------------------------------------- calibración

def fit_calibration(records: list[tuple[dict, dict]]) -> dict:
    """records: (payload_sin_calibrar, resultado). Solo se adopta si mejora fuera de muestra."""
    if len(records) < 400:
        return {}
    half = len(records) // 2
    out = {"n": len(records)}

    p = np.array([[r[0]["goals"]["p_home"], r[0]["goals"]["p_draw"], r[0]["goals"]["p_away"]] for r in records])
    o = np.array([outcome_1x2(r[1]["hg"], r[1]["ag"]) for r in records])

    def ll_t(t, P, O):
        q = np.exp(np.log(np.clip(P, 1e-9, 1)) / t)
        q /= q.sum(1, keepdims=True)
        return -np.mean(np.log(q[np.arange(len(O)), O]))

    t1 = optimize.minimize_scalar(lambda t: ll_t(t, p[:half], o[:half]), bounds=(0.7, 1.4), method="bounded").x
    if ll_t(t1, p[half:], o[half:]) < ll_t(1.0, p[half:], o[half:]) - 0.0005:
        out["1x2_temperature"] = float(optimize.minimize_scalar(
            lambda t: ll_t(t, p, o), bounds=(0.7, 1.4), method="bounded").x)

    def binary(getter, ygetter, key):
        xs, ys = [], []
        for pay, res in records:
            try:
                v, y = getter(pay), ygetter(res)
            except (KeyError, TypeError):
                continue
            if v is None or y is None:
                continue
            xs.append(v)
            ys.append(y)
        if len(xs) < 400:
            return
        x, y = _logit(np.array(xs)), np.array(ys, float)
        h = len(x) // 2

        def nll(ab, X, Y):
            z = ab[0] + ab[1] * X
            return np.mean(np.logaddexp(0, z) - Y * z)

        ab1 = optimize.minimize(nll, [0, 1], args=(x[:h], y[:h])).x
        if nll(ab1, x[h:], y[h:]) < nll([0, 1], x[h:], y[h:]) - 0.0005:
            out[key] = optimize.minimize(nll, [0, 1], args=(x, y)).x.tolist()

    binary(lambda p: p["goals"]["over_2.5"], lambda r: int(r["hg"] + r["ag"] > 2.5), "over_2.5")
    binary(lambda p: p["goals"]["btts"], lambda r: int(r["hg"] > 0 and r["ag"] > 0), "btts")
    binary(lambda p: p["corners"]["over_9.5"],
           lambda r: None if r.get("hc") is None else int(r["hc"] + r["ac"] > 9.5), "corners_over_9.5")
    binary(lambda p: p["cards"]["over_4.5"],
           lambda r: None if r.get("hk") is None else int(r["hk"] + r["ak"] > 4.5), "cards_over_4.5")
    return out
