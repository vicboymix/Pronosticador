"""Estudio (solo lectura): ¿cuánto empeora el pronóstico si faltan los partidos de los últimos días?

El modelo se entrena solo con football-data.co.uk, que publica 2-5 días después. En cada día con partidos se
ajusta con todo lo jugado hasta la víspera y también quitando los últimos LAGS días, y se comparan los mismos
partidos. Uso: python -m pronosticador frescura
"""
from __future__ import annotations

import datetime as dt
import json
import math
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from . import config, pipeline
from .evaluation import outcome_1x2
from .forecast import LeagueModels, load_params

LAGS = (0, 3, 7)


def _day(args) -> list[dict]:
    past, games, day, params = args
    ts = pd.to_datetime(past["date"])
    rows = [{} for _ in games]
    for lag in LAGS:
        lm = LeagueModels(past[ts < pd.Timestamp(day) - pd.Timedelta(days=lag)], day, params)
        for row, r in zip(rows, games):
            pay = lm.forecast(r["home"], r["away"], r["ref_key"] if isinstance(r["ref_key"], str) else None)
            g = pay["goals"]
            p = [g["p_home"], g["p_draw"], g["p_away"]]
            row[f"ll_{lag}"] = -math.log(max(p[outcome_1x2(r["hg"], r["ag"])], 1e-9))
            row[f"o25_{lag}"] = (g["over_2.5"] - (r["hg"] + r["ag"] > 2.5)) ** 2
            for name, a, b, line in (("corners", "hc", "ac", 9.5), ("cards", "hk", "ak", 4.5)):
                if not (pd.isna(r[a]) or pd.isna(r[b])):
                    row[f"{name}_{lag}"] = (pay[name][f"over_{line}"] - (r[a] + r[b] > line)) ** 2
    for row in rows:
        row["fresh"] = bool((ts >= pd.Timestamp(day) - pd.Timedelta(days=LAGS[1])).any())
    return rows


def _report(rows: list[dict]) -> dict:
    d = pd.DataFrame(rows)
    out = {"n": len(d)}
    for m in ("ll", "o25", "corners", "cards"):
        base = d[f"{m}_0"]
        out[m] = {"0": round(float(base.mean()), 4)}
        for lag in LAGS[1:]:
            diff = (d[f"{m}_{lag}"] - base).dropna()
            out[m][str(lag)] = {"diff": round(float(diff.mean()), 5),
                                "se": round(float(diff.std() / math.sqrt(max(len(diff), 1))), 5)}
    return out


def run() -> None:
    cur = config.season_start_year(dt.date.today())
    params, every, short = load_params(), [], []
    with ProcessPoolExecutor() as ex:
        for lg in config.LEAGUES:
            h = pipeline.history(lg)
            days = sorted(h.loc[h["season"] >= cur - 3, "date"].unique())
            jobs = [(h[pd.to_datetime(h["date"]) < pd.Timestamp(d)], h[h["date"] == d].to_dict("records"), d, params)
                    for d in days]
            rows = [r for rs in ex.map(_day, jobs, chunksize=8) for r in rs]
            every += rows
            short += [r for r in rows if r["fresh"]]
            print(lg, json.dumps(_report(rows)), flush=True)
    print("TODAS", json.dumps(_report(every)), flush=True)
    print("CON PARTIDOS EN LOS 3 DÍAS ANTERIORES", json.dumps(_report(short)), flush=True)
