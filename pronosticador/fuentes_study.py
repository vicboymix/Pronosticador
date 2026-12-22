"""Estudio de fuentes de datos (solo lectura: no cambia nada ni publica pronósticos).

Semana a semana, sin mirar el futuro, en las ligas de la app y en las que se quieren añadir:

1. Tarjetas: con y sin el historial del árbitro.
2. Tarjetas usando también las faltas, y córners usando también los remates (datos que ya se descargan).
3. 1X2 y más de 2,5 goles mezclando el modelo con las cuotas previas al partido.

Los pesos de las mezclas se eligen con las temporadas antiguas y se juzgan con las dos últimas.
No usa Highlightly. Uso: python -m pronosticador fuentes
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import traceback
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from . import config, fdcouk, fdorg, names
from .evaluation import market_probs, outcome_1x2
from .forecast import CARD_LINES, CORNER_LINES, load_params, prepare
from .mejoras_study import _nb_dist, _score_dist, _test, _weeks
from .models import CountModel, GoalsModel, goal_markets

log = logging.getLogger(__name__)
CODES = {"SP1": "PD", "E0": "PL", "D1": "BL1", "I1": "SA", "F1": "FL1", "P1": "PPL"}
WEIGHTS = (0.8, 0.6, 0.4)       # peso del propio conteo; el resto, la señal auxiliar
ODDS_WEIGHTS = tuple(round(x / 10, 1) for x in range(11))   # peso de las cuotas


def attach_referees(h: pd.DataFrame, lg: str, matches: list[dict]) -> pd.DataFrame:
    """Árbitro del CSV si lo trae; si no, el de football-data.org de partidos ya jugados."""
    known = set(h["home"]) | set(h["away"])
    stored = {}
    for m in matches:
        if m["referee"]:
            k = (m["season"], names.canonical_team(m["home"], m["home_short"], known),
                 names.canonical_team(m["away"], m["away_short"], known))
            stored[k] = names.referee_key(m["referee"], lg)
    own = [names.referee_key(r, lg) for r in h["referee"]]
    keys = [a or stored.get(k) for a, k in zip(own, zip(h["season"], h["home"], h["away"]))]
    canon = names.unify_referee_keys(keys) if lg != "E0" else {}
    return h.assign(ref_key=[canon.get(k, k) if k else None for k in keys])


def load(lg: str, cur: int) -> tuple[pd.DataFrame, dict]:
    h = prepare(fdcouk.load_history(lg))
    ms = [{"season": cur, "home": m["home_name"], "home_short": m["home_short"], "away": m["away_name"],
           "away_short": m["away_short"], "referee": m["referee"]}
          for m in fdorg.competition_matches(CODES[lg]) if m["status"] == "FINISHED"]
    ms += fdorg.past_referees(lg, CODES[lg], [cur - 1, cur - 2, cur - 3])
    h = attach_referees(h, lg, ms)
    cover = {int(s): {"n": len(g), **{c: round(float(g[c].notna().mean()), 2)
                                       for c in ("ref_key", "hk", "hf", "hc", "hs", "o_h", "a_o25")}}
             for s, g in h.groupby("season")}
    return h, cover


def _fit_blend(h, hc, ac, aux, w, day, xi, use_ref) -> CountModel:
    """CountModel sobre w*conteo + (1-w)*señal auxiliar escalada. La dispersión se mide con el conteo real."""
    past = h[(h["date_ts"] < day) & (h["date_ts"] >= day - pd.Timedelta(days=1100))]
    past = past.dropna(subset=[hc, ac])
    d = past.copy()
    if w < 1:
        x1, x2 = aux
        ok = d[x1].notna() & d[x2].notna()
        conv = (d.loc[ok, hc].sum() + d.loc[ok, ac].sum()) / max(d.loc[ok, x1].sum() + d.loc[ok, x2].sum(), 1)
        d[hc], d[ac] = d[hc].astype(float), d[ac].astype(float)
        d.loc[ok, hc] = w * past.loc[ok, hc] + (1 - w) * conv * d.loc[ok, x1]
        d.loc[ok, ac] = w * past.loc[ok, ac] + (1 - w) * conv * d.loc[ok, x2]
    cm = CountModel(hc, ac, xi=xi, use_referee=use_ref).fit(d, day.date())
    if w < 1:
        wt = np.exp(-xi * (day - past["date_ts"]).dt.days.to_numpy(float))
        refs = past["ref_key"] if use_ref else [None] * len(past)
        mean = np.array([sum(cm.means(a, b, r if isinstance(r, str) else None))
                         for a, b, r in zip(past["home"], past["away"], refs)])
        y = (past[hc] + past[ac]).to_numpy(float)
        ex = np.sum(wt * ((y - mean) ** 2 - mean)) / np.sum(wt * mean ** 2)
        cm.k_total = float(1 / ex) if ex > 1e-3 else 1000.0
    return cm


def _pool(p, q, w):
    z = np.exp((1 - w) * np.log(np.clip(p, 1e-9, 1)) + w * np.log(np.clip(q, 1e-9, 1)))
    return z / z.sum()


def _paired(rows, a, b):
    """Diferencia media b - a (negativa = b mejora) con su error típico."""
    d = np.array([r[b] - r[a] for r in rows if a in r and b in r], float)
    if len(d) < 30:
        return {"n": len(d)}
    return {"n": len(d), "antes": round(float(np.mean([r[a] for r in rows if a in r and b in r])), 5),
            "dif": round(float(d.mean()), 5), "ee": round(float(d.std(ddof=1) / math.sqrt(len(d))), 5)}


def _choose(rows, base, options, old):
    """Mejor opción en temporadas antiguas; se mide en las recientes."""
    train = [r for r in rows if r["season"] in old and base in r]
    if len(train) < 100:
        return None
    best = min([base, *options], key=lambda k: np.mean([r[k] for r in train if k in r]))
    test = [r for r in rows if r["season"] not in old]
    return {"elegida": best, "prueba": _paired(test, base, best)}


def study(args) -> tuple[str, dict]:
    lg, h, seasons, params = args
    try:
        h = h.copy()
        h["date_ts"] = pd.to_datetime(h["date"])
        old = seasons[:2]
        cards, corners, goals = [], [], []
        for day, chunk in _weeks(_test(h, seasons), 7):
            past = h[(h["date_ts"] < day) & (h["date_ts"] >= day - pd.Timedelta(days=365))]
            fits, base = {}, {}
            try:
                fits["k_sin"] = _fit_blend(h, "hk", "ak", None, 1, day, params["xi"], False)
                fits["k_con"] = _fit_blend(h, "hk", "ak", None, 1, day, params["xi"], True)
                fits["c_1"] = _fit_blend(h, "hc", "ac", None, 1, day, params["xi"], False)
                for w in WEIGHTS:
                    fits[f"k_{w}"] = _fit_blend(h, "hk", "ak", ("hf", "af"), w, day, params["xi"], True)
                    fits[f"c_{w}"] = _fit_blend(h, "hc", "ac", ("hs", "as_"), w, day, params["xi"], False)
                for k, (a, b) in {"k": ("hk", "ak"), "c": ("hc", "ac")}.items():
                    t = (past[a] + past[b]).dropna()
                    base[k] = _nb_dist(float(t.mean()), float(t.var()))
                gm = GoalsModel(xi=params["xi"], w_goals=params["w_goals"], ridge=params["ridge"], use_xg=False)
                gm.fit(h, day.date(), config.season_start_year)
            except ValueError as e:
                log.info("%s %s: %s", lg, day.date(), e)
                continue
            for r in chunk.itertuples(index=False):
                ref = r.ref_key if isinstance(r.ref_key, str) else None
                for kind, y1, y2, lines, rows in (("k", r.hk, r.ak, CARD_LINES, cards),
                                                  ("c", r.hc, r.ac, CORNER_LINES, corners)):
                    if pd.isna(y1) or pd.isna(y2):
                        continue
                    y = float(y1 + y2)
                    row = {"season": int(r.season)}
                    row["media"], row["media_ll"], _ = _score_dist(base[kind], y, lines)
                    for name, cm in fits.items():
                        if name[0] != kind:
                            continue
                        rk = ref if ref in cm.params["ref"] else None
                        dist = cm.total_dist(sum(cm.means(r.home, r.away, rk)))
                        row[name], row[name + "_ll"], row[name + "_mae"] = _score_dist(dist, y, lines)
                    if kind == "k":
                        row["n_ref"] = int(fits["k_con"].n_ref.get(ref, 0)) if ref else 0
                    rows.append(row)
                g = goal_markets(gm.score_matrix(r.home, r.away))
                row = {"season": int(r.season)}
                q = market_probs(r.o_h, r.o_d, r.o_a)
                if q is not None:
                    o = outcome_1x2(r.hg, r.ag)
                    p = np.array([g["p_home"], g["p_draw"], g["p_away"]])
                    for w in ODDS_WEIGHTS:
                        z = _pool(p, q, w)
                        row[f"x_{w}"], row[f"hit_{w}"] = -math.log(max(z[o], 1e-9)), float(np.argmax(z) == o)
                if r.a_o25 and r.a_u25 and not pd.isna(r.a_o25) and not pd.isna(r.a_u25):
                    qo = (1 / r.a_o25) / (1 / r.a_o25 + 1 / r.a_u25)
                    y = float(r.hg + r.ag > 2.5)
                    for w in ODDS_WEIGHTS:
                        z = _pool(np.array([g["over_2.5"], 1 - g["over_2.5"]]), np.array([qo, 1 - qo]), w)[0]
                        row[f"o_{w}"] = (z - y) ** 2
                goals.append(row)
        known = [r for r in cards if r["n_ref"] >= 5]
        recent = [r for r in goals if r["season"] not in old]
        xs = [f"x_{w}" for w in ODDS_WEIGHTS[1:]]
        gx = _choose(goals, "x_0.0", xs, old)
        out = {
            "tarjetas_modelo_vs_media": _paired(cards, "media", "k_sin"),
            "tarjetas_arbitro_todas": _paired(cards, "k_sin", "k_con"),
            "tarjetas_arbitro_conocido": _paired(known, "k_sin", "k_con"),
            "tarjetas_arbitro_conocido_ll": _paired(known, "k_sin_ll", "k_con_ll"),
            "tarjetas_arbitro_conocido_error": _paired(known, "k_sin_mae", "k_con_mae"),
            "arbitro_por_temporada": {s: _paired([r for r in known if r["season"] == s], "k_sin", "k_con")
                                      for s in seasons},
            "tarjetas_faltas": _choose(cards, "k_con", [f"k_{w}" for w in WEIGHTS], old),
            "tarjetas_faltas_pesos": {w: _paired(cards, "k_con", f"k_{w}") for w in WEIGHTS},
            "corners_modelo_vs_media": _paired(corners, "media", "c_1"),
            "corners_remates": _choose(corners, "c_1", [f"c_{w}" for w in WEIGHTS], old),
            "corners_remates_pesos": {w: _paired(corners, "c_1", f"c_{w}") for w in WEIGHTS},
            "1x2_cuotas": gx,
            "1x2_acierto": _paired(recent, "hit_0.0", gx["elegida"].replace("x_", "hit_")) if gx else None,
            "1x2_solo_cuotas": _paired(recent, "x_0.0", "x_1.0"),
            "mas25_cuotas": _choose(goals, "o_0.0", [f"o_{w}" for w in ODDS_WEIGHTS[1:]], old),
        }
        return lg, out
    except Exception:  # noqa: BLE001  un fallo en una liga no tumba el estudio
        return lg, {"error": traceback.format_exc()[-1500:]}


def _model_job(args) -> tuple[str, str, list]:
    """Backtest del modelo de la app tal cual ("ahora") o sin señales de apoyo ("antes")."""
    from . import forecast
    from .evaluation import match_metrics, result_dict, walk_forward
    lg, label, h, seasons, params = args
    if label == "antes":
        forecast.CORNERS_W = forecast.CARDS_W = 1.0
    return lg, label, [match_metrics(pay, result_dict(r)) for r, pay in walk_forward(h, seasons, params)]


def compare_model() -> None:
    from . import pipeline
    from .evaluation import summarize
    cur = config.season_start_year(dt.date.today())
    seasons, params = list(range(cur - 3, cur + 1)), load_params()
    jobs = [(lg, label, h, seasons, params) for lg in config.LEAGUES for h in [pipeline.history(lg)]
            for label in ("antes", "ahora")]
    keys = ("n", "logloss_1x2", "corners_mae", "brier_c95", "hit_c95", "cards_mae", "brier_k45", "hit_k45")
    with ProcessPoolExecutor(max(1, os.cpu_count() or 1), max_tasks_per_child=1) as ex:
        for lg, label, rows in ex.map(_model_job, jobs):
            s = summarize(rows)
            print("MODELO", lg, label, json.dumps({k: round(s[k], 4) for k in keys}), flush=True)


def run() -> None:
    if os.environ.get("MEJORAS_PARTS") == "modelo":
        compare_model()
        return
    cur = config.season_start_year(dt.date.today())
    seasons = list(range(cur - 3, cur + 1))
    params = load_params()
    jobs = []
    for lg in CODES:
        try:
            names.UNMAPPED.clear()
            h, cover = load(lg, cur)
            print("COBERTURA", lg, json.dumps(cover), "sin equivalencia", sorted(names.UNMAPPED), flush=True)
            jobs.append((lg, h, seasons, params))
        except Exception:  # noqa: BLE001
            print("ERROR", lg, traceback.format_exc()[-1500:], flush=True)
    with ProcessPoolExecutor(max(1, os.cpu_count() or 1)) as ex:
        for lg, res in ex.map(study, jobs):
            print("RESULTADO", lg, json.dumps(res, ensure_ascii=False), flush=True)
