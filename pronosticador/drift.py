"""Vigilancia del modelo con los pronósticos reales.

Cada pronóstico guardado se convierte en las elecciones que la app daba como más probables
(1X2, más/menos goles, ambos marcan, portería a cero, 1ª parte, remates, paradas, córners, tarjetas, expulsión). Por mercado y por
tramo de probabilidad se compara cuántas se acertaron con cuántas se esperaban acertar. Solo se
avisa cuando la diferencia es mayor de lo que explicaría la suerte (|z| >= Z_ALERT) y hay al
menos MIN_N elecciones, para no corregir a ciegas con pocas jornadas.
"""
from __future__ import annotations

import math
from collections import Counter

from .evaluation import expected_score

MIN_N = 40
Z_ALERT = 2.5
BINS = [(0.0, 0.5, "Menos del 50%"), (0.5, 0.6, "50-60%"), (0.6, 0.7, "60-70%"), (0.7, 0.8, "70-80%"),
        (0.8, 0.9, "80-90%"), (0.9, 1.01, "90% o más")]


# Mercados con varias líneas: (sección del pronóstico, líneas, columnas del resultado, nombre)
COUNTS = [("first_half", (0.5, 1.5, 2.5), ("hthg", "htag"), "goles en la 1ª parte"),
          ("shots", (18.5, 20.5, 22.5, 24.5, 26.5), ("hs", "as_"), "remates"),
          ("sot", (6.5, 7.5, 8.5, 9.5, 10.5), ("hst", "ast"), "remates a puerta"),
          ("saves", (3.5, 4.5, 5.5, 6.5, 7.5), None, "paradas"),
          ("corners", (7.5, 8.5, 9.5, 10.5, 11.5), ("hc", "ac"), "córners"),
          ("cards", (2.5, 3.5, 4.5, 5.5, 6.5), ("hk", "ak"), "tarjetas")]
SCORE_MARKETS = ("Resultado esperado", "Marcador más probable")


def line_label(line: float, unit: str) -> str:
    return f"Más/menos {str(line).replace('.', ',')} {unit}"


# La vigilancia y la cifra "sin repetir líneas" del informe (MAIN en docs/app.js) miran una o pocas líneas por mercado: las demás dicen casi lo mismo en el mismo partido y, con todas,
# saltarían avisos por casualidad.
WATCHED = {"1X2", "Ambos marcan", "Portería a cero del local", "Portería a cero del visitante", "Expulsión", *(line_label(x, "goles") for x in (1.5, 2.5, 3.5)),
           *(line_label(x, "goles en la 1ª parte") for x in (0.5, 1.5)), line_label(24.5, "remates"),
           line_label(8.5, "remates a puerta"), line_label(5.5, "paradas"), line_label(9.5, "córners"),
           line_label(4.5, "tarjetas")}


def all_picks(pay: dict, res: dict) -> list[tuple[str, float, int, object]]:
    """Todos los mercados de un partido jugado: (mercado, probabilidad de la elección, acierto 0/1, lo que pasó).

    La web hace lo mismo en picksOf (docs/app.js): los nombres y las reglas tienen que coincidir."""
    out = []
    g = pay.get("goals") or {}
    hg, ag = res.get("hg"), res.get("ag")
    if hg is None or ag is None:
        return out

    def yes_no(market, p, real):
        if p is None or real is None:
            return
        yes = p >= 0.5
        out.append((market, p if yes else 1 - p, int(bool(real) == yes), bool(real)))

    if g.get("p_home") is not None:
        ps = [g["p_home"], g["p_draw"], g["p_away"]]
        i = ps.index(max(ps))
        real = 0 if hg > ag else (1 if hg == ag else 2)
        out.append(("1X2", ps[i], int(i == real), real))
    for line in (0.5, 1.5, 2.5, 3.5, 4.5):
        yes_no(line_label(line, "goles"), g.get(f"over_{line}"), hg + ag > line)
    yes_no("Ambos marcan", g.get("btts"), hg > 0 and ag > 0)
    yes_no("Portería a cero del local", g.get("home_cs"), ag == 0)
    yes_no("Portería a cero del visitante", g.get("away_cs"), hg == 0)

    def total(a, b):
        return res[a] + res[b] if res.get(a) is not None and res.get(b) is not None else None

    for key, lines, cols, unit in COUNTS:
        if cols:
            t = total(*cols)
        else:   # paradas = remates a puerta que no acaban en gol
            t = None if total("hst", "ast") is None else max(res["hst"] - hg, 0) + max(res["ast"] - ag, 0)
        for line in lines:
            yes_no(line_label(line, unit), (pay.get(key) or {}).get(f"over_{line}"), None if t is None else t > line)
    reds = total("hr", "ar")
    yes_no("Expulsión", (pay.get("red") or {}).get("p_any"), None if reds is None else reds > 0)
    if g.get("top_scores"):
        real = f"{hg}-{ag}"
        for market, s in zip(SCORE_MARKETS, (expected_score(g), g["top_scores"][0])):
            out.append((market, s["p"], int(s["score"] == real), real))
    return out


def picks(pay: dict, res: dict) -> list[tuple[str, float, int]]:
    """(mercado, probabilidad de la elección, acierto 0/1) de los mercados que se vigilan."""
    return [(m, p, hit) for m, p, hit, _ in all_picks(pay, res) if m in WATCHED]


STAT_KEYS = ("n", "hits", "exp", "base", "only", "only_base")
MIN_PROBS = (0.6, 0.7, 0.8)   # seguridad mínima que se puede elegir en el informe


def market_stats(matches: list[list[tuple[str, float, int, object]]]) -> list[dict]:
    """Acierto por mercado (all_picks de cada partido de una liga) y el que daría contestar siempre lo mismo.

    base = aciertos de repetir siempre lo que más veces pasó; only = aciertos nuestros que esa respuesta fija falla;
    only_base = al revés. Con esos dos se sabe si la ventaja es mayor que la suerte.
    min = lo mismo, en el orden de STAT_KEYS, contando solo los pronósticos con al menos esa probabilidad."""
    acc: dict[str, list] = {}
    for ps in matches:
        for market, p, hit, real in ps:
            acc.setdefault(market, []).append((p, hit, real))
    out = []
    for market, rows in acc.items():
        mode = Counter(real for _, _, real in rows).most_common(1)[0][0]

        def count(rs):
            return (len(rs), sum(h for _, h, _ in rs), round(sum(p for p, _, _ in rs), 1),
                    sum(1 for _, _, real in rs if real == mode), sum(1 for _, h, real in rs if h and real != mode),
                    sum(1 for _, h, real in rs if not h and real == mode))
        out.append({"label": market, **dict(zip(STAT_KEYS, count(rows))),
                    "min": {str(t): list(count([r for r in rows if r[0] >= t])) for t in MIN_PROBS}})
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
