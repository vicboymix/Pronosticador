"""Construcción de modelos por liga y pronóstico de un partido."""
from __future__ import annotations

import datetime as dt
import json
import logging
import math

import numpy as np
import pandas as pd

from . import cards_stage, config
from .models import CountModel, GoalsModel, count_markets, goal_markets

log = logging.getLogger(__name__)

CORNER_LINES = (7.5, 8.5, 9.5, 10.5, 11.5)
CARD_LINES = (2.5, 3.5, 4.5, 5.5, 6.5)
# Mercados adicionales: clave -> (columna local, columna visitante, líneas)
EXTRA = {
    "first_half": ("hthg", "htag", (0.5, 1.5, 2.5)),
    "shots": ("hs", "as_", (18.5, 20.5, 22.5, 24.5, 26.5)),
    "sot": ("hst", "ast", (6.5, 7.5, 8.5, 9.5, 10.5)),
    "saves": ("hsv", "asv", (3.5, 4.5, 5.5, 6.5, 7.5)),   # paradas que cada equipo provoca al portero rival
}
# Señales de apoyo (fuentes_study): los remates afinan los córners y las faltas, las tarjetas. En la Serie A
# las faltas no mejoran las tarjetas.
CORNERS_W, CARDS_W, CARDS_W_BY_LEAGUE = 0.6, 0.8, {"I1": 1.0}
# Memoria (xi) y encogimiento propios: remates y paradas aciertan más si pesan más los partidos recientes y se confía
# menos en las diferencias entre equipos (candidatas_study). El resto usa la memoria del modelo de goles.
OWN_FIT = {"shots": (0.007, 30.0), "saves": (0.007, 30.0)}
DEFAULT_PARAMS = {"xi": 0.0019, "w_goals": 0.7, "ridge": 2.0, "use_xg": True}


def load_params() -> dict:
    if config.PARAMS_PATH.exists():
        p = json.loads(config.PARAMS_PATH.read_text())
        return {**DEFAULT_PARAMS, **p.get("goals", {})}
    return dict(DEFAULT_PARAMS)


def prepare(hist: pd.DataFrame) -> pd.DataFrame:
    d = hist.copy()
    d["hk"] = d["hy"] + d["hr"].fillna(0)
    d["ak"] = d["ay"] + d["ar"].fillna(0)
    d["reds"] = d["hr"].fillna(0) + d["ar"].fillna(0)
    for c in ("hthg", "htag", "hs", "as_", "hst", "ast"):
        if c not in d:
            d[c] = np.nan
    # paradas provocadas = remates a puerta propios - goles propios
    d["hsv"] = (d["hst"] - d["hg"]).clip(lower=0)
    d["asv"] = (d["ast"] - d["ag"]).clip(lower=0)
    if "ref_key" not in d:
        d["ref_key"] = None
    return d


class LeagueModels:
    def __init__(self, hist: pd.DataFrame, ref: dt.date, params: dict | None = None, own_fit: bool = True):
        params = params or load_params()
        self.ref = ref
        self.goals = GoalsModel(xi=params["xi"], w_goals=params["w_goals"], ridge=params["ridge"],
                                use_xg=params.get("use_xg", True))
        self.goals.fit(hist, ref, config.season_start_year)
        self.corners = None
        self.cards = None
        self.league = league = hist["league"].iloc[0] if "league" in hist and len(hist) else None
        try:
            self.corners = CountModel("hc", "ac", xi=params["xi"], aux=("hs", "as_"), w_own=CORNERS_W).fit(hist, ref)
        except ValueError as e:
            log.warning("Sin modelo de córners: %s", e)
        try:
            self.cards = CountModel("hk", "ak", xi=params["xi"], use_referee=True, aux=("hf", "af"),
                                    w_own=CARDS_W_BY_LEAGUE.get(league, CARDS_W)).fit(hist, ref)
        except ValueError as e:
            log.warning("Sin modelo de tarjetas: %s", e)
        self.extra = {}
        for key, (hc, ac, _) in EXTRA.items():
            try:
                xi, ridge = OWN_FIT[key] if own_fit and key in OWN_FIT else (params["xi"], CountModel.ridge)
                self.extra[key] = CountModel(hc, ac, xi=xi, ridge=ridge).fit(hist, ref)
            except ValueError as e:
                log.warning("Sin modelo %s: %s", key, e)
        past_all = hist[pd.to_datetime(hist["date"]) < pd.Timestamp(ref)]
        # Media bruta de tarjetas por árbitro (últimos 3 años)
        recent3 = past_all[pd.to_datetime(past_all["date"]) >= pd.Timestamp(ref) - pd.Timedelta(days=1100)]
        rk = recent3.dropna(subset=["ref_key", "hk", "ak"])
        self.ref_avg = {r: (float((g["hk"] + g["ak"]).mean()), int(len(g))) for r, g in rk.groupby("ref_key")}
        self.league_cards_avg = float((recent3["hk"] + recent3["ak"]).mean()) if len(recent3) else None
        past = past_all.dropna(subset=["reds"])
        recent = past.tail(1500)
        self.red_rate = float(recent["reds"].mean()) if len(recent) else 0.2
        self.cards_mean_recent = float((recent["hk"] + recent["ak"]).mean()) if len(recent) else 4.5

    def forecast(self, home: str, away: str, referee: str | None = None, calib: dict | None = None,
                 mult_h: float = 1.0, mult_a: float = 1.0, date: dt.date | None = None,
                 stage: dict | None = None) -> dict:
        """mult_h / mult_a: factor sobre el ataque de cada equipo (p. ej. por bajas). date: día del partido.
        stage: coeficientes de cards_stage; sin ellos, las tarjetas salen solo del modelo por equipo y árbitro."""
        g = goal_markets(self.goals.score_matrix(home, away, mult_h, mult_a))
        out = {"goals": g}
        for key, m in self.extra.items():
            mh, ma = m.means(home, away)
            mh, ma = mh * mult_h, ma * mult_a   # todo escala con el ataque propio
            lines = EXTRA[key][2]
            if key == "first_half":
                from scipy import stats as _st
                kk = np.arange(16)
                dist = _st.poisson.pmf(kk, mh + ma)
                x = count_markets(dist / dist.sum(), lines)
            else:
                x = count_markets(m.total_dist(mh + ma, 80), lines)
            x.update({"mean_home": mh, "mean_away": ma})
            out[key] = x
        if self.corners:
            mh, ma = self.corners.means(home, away)
            c = count_markets(self.corners.total_dist(mh + ma), CORNER_LINES)
            c.update({"mean_home": mh, "mean_away": ma})
            out["corners"] = c
        if self.cards:
            known_ref = referee if referee in self.cards.params["ref"] else None
            mh, ma = self.cards.means(home, away, known_ref)
            k = count_markets(self.cards.total_dist(mh + ma), CARD_LINES)
            k.update({"mean_home": mh, "mean_away": ma, "referee": referee,
                      "referee_matches": int(self.cards.n_ref.get(referee, 0)) if referee else 0,
                      "referee_factor": math.exp(self.cards.params["ref"].get(referee, 0.0)) if referee else None,
                      "referee_avg": self.ref_avg.get(referee, (None, 0))[0] if referee else None,
                      "league_avg": self.league_cards_avg, "base_mean": mh + ma,
                      "match": cards_stage.features(home, away, date or self.ref, *self.goals.rates(home, away))})
            cards_stage.apply(k, self.league, stage)
            out["cards"] = k
            ratio = (mh + ma) / max(self.cards_mean_recent, 0.5)
            lam_r = self.red_rate * ratio
            out["red"] = {"p_any": 1 - math.exp(-lam_r), "expected": lam_r}
        out["raw"] = {k: g[k] for k in ("p_home", "p_draw", "p_away", "over_2.5", "btts")}
        if calib:
            apply_calibration(out, calib)
        out["confidence"] = self.confidence(home, away, referee, out)
        out["fingerprint"] = fingerprint(out)
        return out

    def confidence(self, home, away, referee, out) -> dict:
        n_h = self.goals.n_matches.get(home, 0)
        n_a = self.goals.n_matches.get(away, 0)
        reasons = []
        score = 2
        if min(n_h, n_a) < 8:
            score = 0
            reasons.append("Equipo con pocos partidos recientes en la liga")
        elif min(n_h, n_a) < 20:
            score = 1
            reasons.append("Datos recientes limitados de algún equipo")
        new = set(self.goals.params.get("new", []))
        if home in new or away in new:
            reasons.append("Equipo recién ascendido")
            score = min(score, 1)
        cards_note = None
        if self.cards is not None:
            if not referee:
                cards_note = "Árbitro aún no designado: tarjetas con media de la liga"
            elif self.cards.n_ref.get(referee, 0) < 10:
                cards_note = "Árbitro con poco historial: su efecto está encogido hacia la media"
        level = ["baja", "media", "alta"][score]
        return {"level": level, "reasons": reasons, "cards_note": cards_note,
                "n_home": n_h, "n_away": n_a}


def fingerprint(out: dict) -> dict:
    g = out["goals"]
    f = {k: round(g[k], 4) for k in ("p_home", "p_draw", "p_away", "over_2.5", "btts")}
    if "corners" in out:
        f["corners"] = round(out["corners"]["mean"], 3)
    for k in ("shots", "sot", "saves", "first_half"):
        if k in out:
            f[k] = round(out[k]["mean"], 3)
    if "absences" in out:
        f["abs"] = [out["absences"].get("home_factor"), out["absences"].get("away_factor")]
    ctx = out.get("context") or {}
    if ctx:
        f["rest"] = [ctx.get("rest_home"), ctx.get("rest_away"), ctx.get("europe_home"), ctx.get("europe_away")]
    if "cards" in out:
        f["cards"] = round(out["cards"]["mean"], 3)
        f["referee"] = out["cards"].get("referee")
    # una versión nueva del modelo vuelve a congelar el pronóstico, para saber qué versión lo hizo
    from . import config as _cfg
    f["model"] = _cfg.MODEL_VERSION
    return f


# ---------------------------------------------------------------- calibración

def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def _keep_order(sec: dict, line: float | None) -> None:
    """Solo se recalibra una línea: las vecinas se ajustan para que "más de 10,5" nunca supere a "más de 9,5"."""
    if line is None:
        return
    p = sec[f"over_{line}"]
    for k in [k for k in sec if k.startswith("over_")]:
        other = float(k[5:])
        if other < line:
            sec[k] = max(sec[k], p)
        elif other > line:
            sec[k] = min(sec[k], p)


def apply_calibration(out: dict, calib: dict) -> None:
    g = out["goals"]
    t = calib.get("1x2_temperature")
    if t and abs(t - 1) > 1e-6:
        p = np.array([g["p_home"], g["p_draw"], g["p_away"]])
        q = np.exp(np.log(np.clip(p, 1e-9, 1)) / t)
        q /= q.sum()
        g["p_home"], g["p_draw"], g["p_away"] = map(float, q)
    for key, path in (("over_2.5", ("goals", "over_2.5")), ("btts", ("goals", "btts")),
                      ("corners_over_9.5", ("corners", "over_9.5")), ("cards_over_4.5", ("cards", "over_4.5"))):
        ab = calib.get(key)
        sec = out.get(path[0])
        if ab and sec is not None and path[1] in sec:
            a, b = ab
            sec[path[1]] = float(1 / (1 + math.exp(-(a + b * _logit(sec[path[1]])))))
            _keep_order(sec, float(path[1][5:]) if path[1].startswith("over_") else None)
    out["calibrated"] = True
