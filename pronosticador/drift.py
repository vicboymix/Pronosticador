"""Vigilancia del modelo con los pronósticos reales.

Cada pronóstico guardado se convierte en las elecciones que la app daba como más probables
(1X2, más/menos goles, ambos marcan, 1ª parte, córners, tarjetas, expulsión). Por mercado y por
tramo de probabilidad se compara cuántas se acertaron con cuántas se esperaban acertar. Solo se
avisa cuando la diferencia es mayor de lo que explicaría la suerte (|z| >= Z_ALERT) y hay al
menos MIN_N elecciones, para no corregir a ciegas con pocas jornadas.
"""
from __future__ import annotations

import math

MIN_N = 40
Z_ALERT = 2.5
BINS = [(0.0, 0.5, "Menos del 50%"), (0.5, 0.6, "50-60%"), (0.6, 0.7, "60-70%"), (0.7, 0.8, "70-80%"),
        (0.8, 0.9, "80-90%"), (0.9, 1.01, "90% o más")]


def _ou(out, market, over, total, line):
    if over is None or total is None:
        return
    is_over = over >= 0.5
    out.append((market, over if is_over else 1 - over, int((total > line) == is_over)))


def picks(pay: dict, res: dict) -> list[tuple[str, float, int]]:
    """(mercado, probabilidad de la elección, acierto 0/1) de un partido jugado."""
    out = []
    g = pay.get("goals") or {}
    hg, ag = res.get("hg"), res.get("ag")
    if hg is None or ag is None:
        return out
    if g.get("p_home") is not None:
        ps = [g["p_home"], g["p_draw"], g["p_away"]]
        i = ps.index(max(ps))
        real = 0 if hg > ag else (1 if hg == ag else 2)
        out.append(("1X2", ps[i], int(i == real)))
    for line in (1.5, 2.5, 3.5):
        _ou(out, f"Más/menos {str(line).replace('.', ',')} goles", g.get(f"over_{line}"), hg + ag, line)
    if g.get("btts") is not None:
        yes = g["btts"] >= 0.5
        out.append(("Ambos marcan", g["btts"] if yes else 1 - g["btts"], int((hg > 0 and ag > 0) == yes)))
    fh = pay.get("first_half") or {}
    ht = res["hthg"] + res["htag"] if res.get("hthg") is not None and res.get("htag") is not None else None
    _ou(out, "Gol en la 1ª parte", fh.get("over_0.5"), ht, 0.5)
    _ou(out, "Más/menos 1,5 goles en la 1ª parte", fh.get("over_1.5"), ht, 1.5)
    tot = lambda a, b: res[a] + res[b] if res.get(a) is not None and res.get(b) is not None else None
    _ou(out, "Más/menos 9,5 córners", (pay.get("corners") or {}).get("over_9.5"), tot("hc", "ac"), 9.5)
    _ou(out, "Más/menos 4,5 tarjetas", (pay.get("cards") or {}).get("over_4.5"), tot("hk", "ak"), 4.5)
    red = (pay.get("red") or {}).get("p_any")
    reds = tot("hr", "ar")
    if red is not None and reds is not None:
        yes = red >= 0.5
        out.append(("Expulsión", red if yes else 1 - red, int((reds > 0) == yes)))
    return out


def _bin(p: float) -> str:
    return next(lbl for lo, hi, lbl in BINS if lo <= p < hi)


def _group(rows: list[tuple[float, int]]) -> dict:
    n = len(rows)
    hits = sum(h for _, h in rows)
    exp = sum(p for p, _ in rows)
    var = sum(p * (1 - p) for p, _ in rows)
    z = (hits - exp) / math.sqrt(var) if var > 0 else 0.0
    if n < MIN_N:
        status = "pocos_datos"
    elif z <= -Z_ALERT:
        status = "acierta_menos"
    elif z >= Z_ALERT:
        status = "acierta_mas"
    else:
        status = "ok"
    return {"n": n, "hits": hits, "hit_rate": hits / n if n else None, "expected": exp / n if n else None,
            "z": round(z, 2), "status": status}


def summarize(entries: list[tuple[str, list[tuple[str, float, int]]]]) -> dict:
    """entries: (liga, picks) por partido. Devuelve grupos por liga (y 'ALL') por mercado y por tramo."""
    acc: dict = {}
    for league, ps in entries:
        for lg in (league, "ALL"):
            d = acc.setdefault(lg, {"markets": {}, "bins": {}})
            for market, p, hit in ps:
                d["markets"].setdefault(market, []).append((p, hit))
                d["bins"].setdefault(_bin(p), []).append((p, hit))
    order = [b[2] for b in BINS]
    out = {}
    for lg, d in acc.items():
        out[lg] = {"markets": [{"label": k, **_group(v)} for k, v in d["markets"].items()],
                   "bins": [{"label": k, **_group(d["bins"][k])} for k in order if k in d["bins"]]}
    return {"min_n": MIN_N, "z_alert": Z_ALERT, "leagues": out}


def flagged(summary: dict) -> list[dict]:
    """Grupos que se salen de lo esperado (para el aviso de arriba)."""
    out = []
    for lg, d in summary.get("leagues", {}).items():
        for kind in ("markets", "bins"):
            for g in d[kind]:
                if g["status"] in ("acierta_menos", "acierta_mas"):
                    out.append({"league": lg, "kind": kind, **g})
    return out
