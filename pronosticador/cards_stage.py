"""Ajuste de las tarjetas con datos del partido: igualdad entre los equipos, derbi y momento de la temporada.

Parte de la media del modelo de tarjetas (equipos y árbitro) y la corrige con coeficientes que el backtest de cada
lunes vuelve a estimar. En el backtest, cada temporada usa coeficientes de las anteriores, para no mirar el futuro.
El estudio que lo justifica está en candidatas_study.py.
"""
from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np
from scipy import optimize, special

from . import config

FEATURES = ("igualdad", "derbi", "fase")
MIN_ROWS = 1000     # con menos partidos no se ajusta y quedan las tarjetas del modelo


def features(home: str, away: str, date: dt.date, lh: float, la: float) -> dict:
    """lh, la: goles esperados de cada equipo sin bajas ni otros ajustes."""
    season = config.season_start_year(date)
    return {"igualdad": abs(math.log(lh / la)), "derbi": float(frozenset((home, away)) in config.DERBIES),
            "fase": (date - dt.date(season, 8, 15)).days / 280}


def fit_nb(X: np.ndarray, y: np.ndarray, start: int) -> np.ndarray:
    """Regresión log-lineal binomial negativa; devuelve los coeficientes y, al final, log(k). `start`: columna de log(media)."""
    def nll(b):
        k = math.exp(b[-1])
        mu = np.exp(np.clip(X @ b[:-1], -5, 5))
        ll = special.gammaln(y + k) - special.gammaln(k) - special.gammaln(y + 1) + k * np.log(k / (k + mu)) \
            + y * np.log(mu / (k + mu))
        g = X.T @ ((y - mu) * k / (k + mu))
        gk = k * np.sum(special.digamma(y + k) - special.digamma(k) + np.log(k / (k + mu)) + (mu - y) / (k + mu))
        return -ll.sum(), -np.append(g, gk)
    x0 = np.zeros(X.shape[1] + 1)
    x0[start], x0[-1] = 1.0, 3.0
    return optimize.minimize(nll, x0, jac=True, method="L-BFGS-B", bounds=[(None, None)] * X.shape[1] + [(0, 6.9)]).x


def fit(rows: list[tuple[str, dict, float]]) -> dict | None:
    """rows: (liga, pronóstico["cards"], tarjetas reales) de partidos ya jugados."""
    if len(rows) < MIN_ROWS:
        return None
    lgs = sorted({lg for lg, _, _ in rows})
    X = np.array([[float(lg == g) for g in lgs] + [math.log(c["base_mean"])] + [c["match"][f] for f in FEATURES]
                  for lg, c, _ in rows])
    b = fit_nb(X, np.array([y for *_, y in rows], float), len(lgs))
    n = len(lgs)
    return {"n": len(rows), "league": dict(zip(lgs, b[:n].tolist())), "log_mean": float(b[n]),
            **dict(zip(FEATURES, b[n + 1:-1].tolist())), "k": math.exp(b[-1])}


def apply(cards: dict, league: str | None, coef: dict | None) -> None:
    """Corrige en el sitio la media y las líneas. Sin coeficientes para la liga no cambia nada."""
    from .models import nb_dist
    if not coef or league not in coef["league"]:
        return
    base = cards["base_mean"]
    mean = math.exp(coef["league"][league] + coef["log_mean"] * math.log(base)
                    + sum(coef[f] * cards["match"][f] for f in FEATURES))
    dist = nb_dist(mean, coef["k"])
    k = np.arange(len(dist))
    for key in [x for x in cards if x.startswith("over_")]:
        cards[key] = float(dist[k > float(key[5:])].sum())
    for key in ("mean_home", "mean_away"):
        cards[key] *= mean / base
    cards["mean"] = float((k * dist).sum())


def load() -> dict | None:
    return json.loads(config.CARDS_STAGE_PATH.read_text()) if config.CARDS_STAGE_PATH.exists() else None
