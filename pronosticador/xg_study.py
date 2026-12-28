"""Estudio de los goles esperados (xG) frente a los tiros a puerta (solo lectura: no cambia nada).

Understat no da datos desde noviembre de 2026, así que el xG de temporadas pasadas se toma del archivo de sus
cifras que xGTables ofrece para descargar (https://www.xgtables.io/understat-data/). Solo se usa para medir.

Semana a semana, sin mirar el futuro. El peso de cada señal se elige con las temporadas antiguas y se juzga con
las dos últimas completas. La temporada actual se mide aparte, con el xG de Highlightly que haya en la caché.

Uso: python -m pronosticador xg
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
import requests

from . import config, names
from .evaluation import outcome_1x2
from .forecast import load_params
from .mejoras_study import _test, _weeks
from .models import GoalsModel, goal_markets

URL = "https://www.xgtables.io/history/{slug}/{season}/fixtures.csv"
SLUGS = {"SP1": "la-liga", "E0": "epl", "D1": "bundesliga", "I1": "serie-a"}
SIGNALS = ("tiros", "xg", "mezcla")
WEIGHTS = (0.15, 0.3, 0.5, 0.7)      # peso de los goles reales; el resto, la señal
XIS = (0.003, 0.0045)
METRICS = ("ll", "marcador", "o25", "btts", "acierto")


def _column(df: pd.DataFrame, *cands: str) -> str:
    for c in cands:
        if c in df.columns:
            return c
    raise KeyError(f"Ninguna de {cands} en {list(df.columns)}")


def archive(lg: str, seasons: list[int], known: set[str]) -> pd.DataFrame:
    out = []
    for s in seasons:
        r = requests.get(URL.format(slug=SLUGS[lg], season=s), timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        if s == seasons[0]:
            print("COLUMNAS", lg, list(df.columns), flush=True)
        h, a = _column(df, "home", "home_team", "home_club"), _column(df, "away", "away_team", "away_club")
        xh = _column(df, "understat_home_xg", "published_home_xg", "home_xg")
        xa = _column(df, "understat_away_xg", "published_away_xg", "away_xg")
        out.append(pd.DataFrame({"season": s, "home": [names.canonical_team(x, None, known) for x in df[h]],
                                 "away": [names.canonical_team(x, None, known) for x in df[a]],
                                 "hxg": pd.to_numeric(df[xh], errors="coerce"),
                                 "axg": pd.to_numeric(df[xa], errors="coerce")}))
    return pd.concat(out, ignore_index=True).drop_duplicates(["season", "home", "away"], keep="last")


def _with_signal(h: pd.DataFrame, signal: str, cut) -> pd.DataFrame:
    """Histórico anterior a `cut` con la señal elegida en hxg/axg (el modelo la usa en lugar de los tiros)."""
    d = h[pd.to_datetime(h["date"]) < cut]
    if signal != "mezcla":
        return d
    ok = d["hst"].notna() & d["ast"].notna()
    conv = (d.loc[ok, "hg"].sum() + d.loc[ok, "ag"].sum()) / (d.loc[ok, "hst"].sum() + d.loc[ok, "ast"].sum())
    return d.assign(hxg=(d["hxg"] + conv * d["hst"]) / 2, axg=(d["axg"] + conv * d["ast"]) / 2)


def _job(args):
    h, seasons, signal, xi, w, ridge = args
    rows = []
    for cut, chunk in _weeks(_test(h, seasons), 7):
        gm = GoalsModel(xi=xi, w_goals=w, ridge=ridge, use_xg=signal != "tiros")
        try:
            gm.fit(_with_signal(h, signal, cut), cut.date(), config.season_start_year)
        except ValueError:
            continue
        for r in chunk.itertuples(index=False):
            hg, ag = int(r.hg), int(r.ag)
            m = gm.score_matrix(r.home, r.away)
            g = goal_markets(m)
            p = np.array([g["p_home"], g["p_draw"], g["p_away"]])
            o = outcome_1x2(hg, ag)
            rows.append({"key": (int(r.season), r.home, r.away), "season": int(r.season), "p": p,
                         "ll": -np.log(max(p[o], 1e-9)), "acierto": float(p.argmax() == o),
                         "marcador": -np.log(max(m[min(hg, 10), min(ag, 10)], 1e-9)),
                         "o25": (g["over_2.5"] - (hg + ag > 2.5)) ** 2,
                         "btts": (g["btts"] - (hg > 0 and ag > 0)) ** 2})
    return rows


def _summary(rows) -> dict:
    return {"n": len(rows), **{k: round(float(np.mean([r[k] for r in rows])), 5) for k in METRICS}}


def _compare(new, old) -> dict:
    """Diferencia por partido (nuevo - actual) con intervalo del 95 % por remuestreo de partidos."""
    ref = {r["key"]: r for r in old}
    pairs = [(r, ref[r["key"]]) for r in new if r["key"] in ref]
    rng = np.random.default_rng(1)
    out = {"n": len(pairs)}
    for k in METRICS:
        d = np.array([a[k] - b[k] for a, b in pairs])
        bs = d[rng.integers(0, len(d), (2000, len(d)))].mean(1)
        out[k] = [round(float(x), 5) for x in (d.mean(), *np.percentile(bs, [2.5, 97.5]))]
    ch = np.array([np.abs(a["p"] - b["p"]).max() for a, b in pairs])
    out["cambio_prob_medio"], out["cambio_prob_p95"] = round(float(ch.mean()), 4), round(float(np.quantile(ch, .95)), 4)
    out["cambia_favorito"] = round(float(np.mean([a["p"].argmax() != b["p"].argmax() for a, b in pairs])), 4)
    return out


def run() -> None:
    from .pipeline import history
    cur = config.season_start_year(dt.date.today())
    params = load_params()
    base = ("tiros", params["xi"], params["w_goals"])
    choose, judge = [cur - 4, cur - 3], [cur - 2, cur - 1]
    past, now = {}, {}
    for lg in config.LEAGUES:
        h = history(lg)
        now[lg] = h
        d = h[h["season"] < cur].drop(columns=["hxg", "axg"]).reset_index(drop=True)
        names.UNMAPPED.clear()
        x = archive(lg, sorted(int(s) for s in d["season"].unique()), set(d["home"]))
        past[lg] = d.merge(x, on=["season", "home", "away"], how="left")
        ok = past[lg]["hxg"].notna()
        print("COBERTURA", lg, json.dumps({
            "archivo": {int(s): round(float(v), 3) for s, v in ok.groupby(past[lg]["season"]).mean().items()},
            "highlightly_actual": [int(h.loc[h["season"] == cur, "hxg"].notna().sum()), int((h["season"] == cur).sum())],
            "sin_equivalencia": sorted(names.UNMAPPED)}, ensure_ascii=False), flush=True)
    combos = sorted({(s, xi, w) for s in SIGNALS for xi in XIS for w in WEIGHTS} | {base})
    jobs = [(c, lg) for c in combos for lg in past]
    with ProcessPoolExecutor(os.cpu_count() or 1) as ex:
        res = dict(zip(jobs, ex.map(_job, [(past[lg], choose + judge, c[0], c[1], c[2], params["ridge"])
                                          for c, lg in jobs])))
        cur_jobs = [(lg, s) for lg in now for s in ("tiros", "xg")]
        res_now = dict(zip(cur_jobs, ex.map(_job, [(now[lg], [cur], s, params["xi"], params["w_goals"],
                                                    params["ridge"]) for lg, s in cur_jobs])))

    def rows(c, seasons, lgs=past):
        return [r for lg in lgs for r in res[(c, lg)] if r["season"] in seasons]

    for c in combos:
        print("REJILLA", c, "elegir", json.dumps(_summary(rows(c, choose))),
              "juzgar", json.dumps(_summary(rows(c, judge))), flush=True)
    for s in SIGNALS:
        best = min((c for c in combos if c[0] == s), key=lambda c: _summary(rows(c, choose))["ll"])
        for label, c in (("mismos pesos", (s, *base[1:])), ("mejor", best)):
            print("RESULTADO", s, label, c, json.dumps(_compare(rows(c, judge), rows(base, judge))), flush=True)
            print("RESULTADO 4 temporadas", s, label, c,
                  json.dumps(_compare(rows(c, choose + judge), rows(base, choose + judge))), flush=True)
            for lg in past:
                print("  LIGA", lg, s, label, json.dumps(_compare(rows(c, judge, [lg]), rows(base, judge, [lg]))),
                      flush=True)
    for lg in now:
        print("ACTUAL", lg, json.dumps(_compare(res_now[(lg, "xg")], res_now[(lg, "tiros")])), flush=True)
