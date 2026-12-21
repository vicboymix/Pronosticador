"""Relación entre mercados de un mismo partido, para la calculadora de combinadas.

Cada selección de una combinada conserva la probabilidad que da la app. Lo que se añade aquí es
cuánto se mueven juntos los mercados del mismo partido cuando el resultado se aparta de lo esperado
(por ejemplo, si hay más remates a puerta de lo previsto suele haber más paradas y más goles).

Se mide en el backtest, sin mirar el futuro: para cada partido se compara lo que pasó con lo que el
modelo esperaba y se calcula la correlación de rangos (Spearman) de esas sorpresas entre mercados.
Después se pasa a la correlación de una cópula normal, que es lo que usa la calculadora.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import stats

# Variables latentes: diferencia de goles, goles totales, ambos marcan, goles 1ª parte, córners,
# tarjetas, remates, remates a puerta y paradas.
VARS = ["gd", "tg", "btts", "fh", "corners", "cards", "shots", "sot", "saves"]
MIN_ROWS = 200


def _surprise(pay: dict, res: dict) -> dict | None:
    g = pay.get("goals") or {}
    hg, ag = res.get("hg"), res.get("ag")
    if hg is None or ag is None or g.get("xg_home") is None:
        return None
    out = {"gd": (hg - ag) - (g["xg_home"] - g["xg_away"]),
           "tg": (hg + ag - g["xg_home"] - g["xg_away"]) / math.sqrt(max(g["xg_home"] + g["xg_away"], 0.1))}
    if g.get("btts") is not None:
        out["btts"] = int(hg > 0 and ag > 0) - g["btts"]

    def count(key, actual):
        d = pay.get(key) or {}
        if actual is not None and d.get("mean"):
            out[key] = (actual - d["mean"]) / math.sqrt(d["mean"])

    tot = lambda a, b: res[a] + res[b] if res.get(a) is not None and res.get(b) is not None else None
    count("first_half", tot("hthg", "htag"))
    count("corners", tot("hc", "ac"))
    count("cards", tot("hk", "ak"))
    count("shots", tot("hs", "as_"))
    sot = tot("hst", "ast")
    count("sot", sot)
    if sot is not None:
        count("saves", max(res["hst"] - hg, 0) + max(res["ast"] - ag, 0))
    if "first_half" in out:
        out["fh"] = out.pop("first_half")
    return out


def _nearest_psd(c: np.ndarray) -> np.ndarray:
    w, v = np.linalg.eigh(c)
    c2 = v @ np.diag(np.clip(w, 1e-4, None)) @ v.T
    d = np.sqrt(np.diag(c2))
    return c2 / np.outer(d, d)


def fit_corr(records: list[tuple[dict, dict]]) -> dict | None:
    """Matriz de correlación de la cópula normal entre VARS, con cuántos partidos sostienen cada par."""
    rows = [s for s in (_surprise(p, r) for p, r in records) if s]
    if len(rows) < MIN_ROWS:
        return None
    k = len(VARS)
    c, n = np.eye(k), np.zeros((k, k), dtype=int)
    for i in range(k):
        for j in range(i + 1, k):
            pairs = [(r[VARS[i]], r[VARS[j]]) for r in rows if VARS[i] in r and VARS[j] in r]
            n[i, j] = n[j, i] = len(pairs)
            if len(pairs) < MIN_ROWS:
                continue
            x, y = zip(*pairs)
            rho_s = stats.spearmanr(x, y).statistic
            if not np.isfinite(rho_s):
                continue
            # Spearman -> correlación de Pearson de la cópula normal
            c[i, j] = c[j, i] = 2 * math.sin(math.pi * rho_s / 6)
    c = _nearest_psd(c)
    return {"vars": VARS, "corr": [[round(float(x), 3) for x in row] for row in c], "n": len(rows),
            "pairs_n": n.tolist()}
