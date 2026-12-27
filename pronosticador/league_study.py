"""Estudio previo a añadir una liga (solo lectura: no cambia nada ni publica pronósticos).

1. Backtest semana a semana sin mirar el futuro con los parámetros actuales, junto a LaLiga y Premier.
2. Referencia simple: las frecuencias de la liga hasta esa semana, sin mirar los equipos.
3. Recalibración fuera de muestra.
4. Fuentes de la temporada actual: calendario, árbitros, nombres de equipos, ESPN y Highlightly (pocas peticiones).

Uso: python -m pronosticador liga   (LIGA=I1 por defecto)
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from . import config, espn_stats, fdcouk, fdorg, highlightly, names, referees
from .evaluation import fit_calibration, match_metrics, outcome_1x2, result_dict, summarize, walk_forward
from .forecast import load_params, prepare

log = logging.getLogger(__name__)
CANDIDATES = {
    "D1": {"fdorg": "BL1", "espn": "ger.1", "hl": "Bundesliga", "country": "DE"},
    "I1": {"fdorg": "SA", "espn": "ita.1", "hl": "Serie A", "country": "IT"},
}
HL_CALLS = 8     # máximo de peticiones a Highlightly del estudio


def _baseline(hist: pd.DataFrame, seasons: list[int]) -> dict:
    """Pronosticar siempre las frecuencias de la liga en los 3 años anteriores a cada semana."""
    d = hist.copy()
    d["date"] = pd.to_datetime(d["date"])
    d["o"] = [outcome_1x2(a, b) for a, b in zip(d["hg"], d["ag"])]
    d["tot"], d["cor"], d["car"] = d["hg"] + d["ag"], d["hc"] + d["ac"], d["hk"] + d["ak"]
    test = d[d["season"].isin(seasons)]
    rows = []
    for cur, g in test.groupby(pd.Grouper(key="date", freq="7D")):
        past = d[(d["date"] < cur) & (d["date"] >= cur - pd.Timedelta(days=1100))]
        if not len(g) or len(past) < 100:
            continue
        p = np.bincount(past["o"], minlength=3) / len(past)
        for r in g.itertuples(index=False):
            m = {"hit_1x2": int(np.argmax(p) == r.o), "logloss_1x2": -math.log(p[r.o]),
                 "brier_o25": ((past["tot"] > 2.5).mean() - (r.tot > 2.5)) ** 2}
            if not pd.isna(r.cor):
                pc = past["cor"].dropna()
                m["corners_err"] = pc.mean() - r.cor
                m["brier_c95"] = ((pc > 9.5).mean() - (r.cor > 9.5)) ** 2
            if not pd.isna(r.car):
                pk = past["car"].dropna()
                m["cards_err"] = pk.mean() - r.car
                m["brier_k45"] = ((pk > 4.5).mean() - (r.car > 4.5)) ** 2
            rows.append(m)
    return summarize(rows)


def _metrics(h: pd.DataFrame, seasons: list[int]) -> list[tuple[int, dict]]:
    return [(int(r.season), match_metrics(pay, result_dict(r))) for r, pay in walk_forward(h, seasons, load_params())]


def _one(lg: str) -> dict:
    h = fdcouk.load_history(lg)
    h = prepare(h)
    h["ref_key"] = [names.referee_key(r, lg) for r in h["referee"]]
    cur = config.season_start_year(dt.date.today())
    seasons = list(range(cur - 3, cur + 1))
    recs = walk_forward(h, seasons, load_params())
    rows, records = [], []
    for r, pay in recs:
        res = result_dict(r)
        rows.append(match_metrics(pay, res))
        records.append((pay, res))
    cols = ["hc", "hy", "hr", "hs", "hst", "hthg", "referee", "c_h"]
    cover = {int(s): {"partidos": len(g), **{c: round(float(g[c].notna().mean()), 2) for c in cols}}
             for s, g in h.groupby("season")}
    return {"league": lg, "coverage": cover, "overall": summarize(rows),
            "by_season": {s: summarize([m for (r, _), m in zip(recs, rows) if int(r.season) == s]) for s in seasons},
            "baseline": _baseline(h, seasons), "calibration": fit_calibration(records),
            "teams": sorted(set(h.loc[h["season"] == cur, "home"]))}


def sources(lg: str, known: set[str]) -> dict:
    meta = CANDIDATES[lg]
    now = dt.datetime.now(dt.timezone.utc)
    out: dict = {}
    names.UNMAPPED.clear()
    cur = config.season_start_year(now.date())
    ms = fdorg.competition_matches(meta["fdorg"])
    out["fdorg"] = {"partidos": len(ms), "estados": Counter(m["status"] for m in ms),
                    "terminados_con_arbitro": sum(bool(m["referee"]) for m in ms if m["status"] == "FINISHED"),
                    "por_jugar_con_arbitro": sum(bool(m["referee"]) for m in ms if m["status"] in ("TIMED", "SCHEDULED")),
                    "proximos": sorted(m["utc"] for m in ms if m["utc"] and m["utc"] > now.isoformat())[:3]}
    out["nombres_fdorg"] = {m["home_name"]: names.canonical_team(m["home_name"], m["home_short"], known) for m in ms}
    out["fdorg_arbitros"] = Counter(m["referee"] for m in ms if m["referee"]).most_common(40)
    for s in (cur - 1, cur - 2):
        old = fdorg.competition_matches(meta["fdorg"], s)
        out[f"fdorg_{s}"] = {"partidos": len(old), "con_arbitro": sum(bool(m["referee"]) for m in old)}
    done = sorted((m for m in ms if m["status"] == "FINISHED"), key=lambda m: m["utc"], reverse=True)
    if done:
        board = espn_stats._scoreboard(meta["espn"], done[0]["utc"][:10])
        out["espn"] = [[*e["home"], names.match_known(*e["home"], known), *e["away"],
                        names.match_known(*e["away"], known)] for e in board]
    # Highlightly: a las consultas propias se les pone un tope bajo
    if highlightly.key() and done:
        b = highlightly.Budget()
        b.used_run = highlightly.PER_RUN_CAP - HL_CALLS
        date = done[0]["utc"][:10]
        res = {}
        for label, extra in (("con_pais", {"countryCode": meta["country"]}), ("sin_pais", {})):
            data = highlightly._get("/matches", b, leagueName=meta["hl"], date=date, season=cur, **extra)
            items = (data or {}).get("data", [])
            res[label] = [[m["id"], m["homeTeam"]["name"], m["awayTeam"]["name"],
                           (m.get("country") or {}).get("code"), names.match_known(m["homeTeam"]["name"], None, known)]
                          for m in items]
        det = []
        cands = [i for i in (res["con_pais"] or res["sin_pais"]) if i[4]]
        for it in cands[:3]:
            d = highlightly._get(f"/matches/{it[0]}", b)
            m = (d[0] if isinstance(d, list) and d else d) or {}
            keys = [s.get("displayName") for bl in m.get("statistics") or [] for s in bl.get("statistics") or []]
            det.append({"partido": it[1:3], "arbitro": (m.get("referee") or {}).get("name"),
                        "hay_xg": "Expected Goals" in keys, "n_estadisticas": len(set(keys))})
        res["detalle"] = det
        out["highlightly"] = res
    out["sin_equivalencia"] = sorted(names.UNMAPPED)
    return out


# Artículos con las designaciones de las jornadas 1 a 16 de 2026-27
NAPOLI_ARTICLES = [
    "2026/08/19/ufficiale-serie-a-gli-arbitri-designati-per-la-1-giornata-del-torneo/",
    "2026/08/26/ufficiale-serie-a-tutti-gli-arbitri-designati-per-la-2-giornata/",
    "2026/09/02/ufficiale-serie-a-gli-arbitri-designati-per-la-3-giornata/",
    "2026/09/09/designazioni-arbitrali-serie-a-quarta-giornata-i-direttori-di-gara/",
    "2026/09/16/ufficiale-serie-a-gli-arbitri-designati-per-la-v-giornata-massa-per-il-big-match/",
    "2026/10/07/ufficiale-serie-a-gli-arbitri-designati-per-la-vi-giornata/",
    "2026/10/14/ufficiale-vii-giornata-di-serie-a-tutti-gli-arbitri-designati/",
    "2026/10/21/ufficiale-serie-a-gli-arbitri-designati-per-lviii-giornata/",
    "2026/10/26/ufficiale-serie-a-gli-arbitri-designati-per-la-ix-giornata/",
    "2026/10/30/ufficiale-serie-a-tutti-gli-arbitri-designati-per-la-x-giornata/",
    "2026/11/04/ufficiale-serie-a-gli-arbitri-designati-per-dirigere-lxi-giornata/",
    "2026/11/18/ufficiale-serie-a-gli-arbitri-designati-per-la-xii-giornata/",
    "2026/11/26/ufficiale-serie-a-tutti-gli-arbitri-designati-per-la-xiii-giornata/",
    "2026/12/02/ufficiale-serie-a-tutti-gli-arbitri-designati-per-la-xiv-giornata/",
    "2026/12/10/ufficiale-serie-a-gli-arbitri-designati-per-la-xv-giornata/",
    "2026/12/16/ufficiale-serie-a-gli-arbitri-designati-per-la-xvi-giornata/",
]


def napoli() -> None:
    """Árbitros de Il Napoli Online de toda la temporada frente a los que pitaron según football-data.org."""
    now = dt.datetime.now(dt.timezone.utc)
    cur = config.season_start_year(now.date())
    known = set(fdcouk.load_history("I1").query("season == @cur")["home"])
    real, past = {}, [r["referee"] for r in fdorg.past_referees("I1", "SA", [cur - 1, cur - 2, cur - 3])]
    for m in fdorg.competition_matches("SA"):
        if m["status"] == "FINISHED" and m["referee"]:
            real[names.canonical_team(m["home_name"], m["home_short"], known),
                 names.canonical_team(m["away_name"], m["away_short"], known)] = (m["utc"], m["referee"])
    print("NAPOLI recientes", referees.napoli_articles(now, days=14))
    urls = [f"{referees.NAPOLI}/{p}" for p in NAPOLI_ARTICLES]
    same = read = matched = 0
    for u in urls:
        time.sleep(15)
        day = "-".join(u.split("/")[3:6])
        # solo lo que se sabía al publicarse el artículo
        hist = past + [ref for utc, ref in real.values() if utc[:10] < day]
        art, bad = referees.parse_napoli(referees._nap_get(u), known), []
        read += len(art["matches"])
        for d in art["matches"]:
            got = referees.referee_from_surname(d["referee"], hist)
            r = real.get((d["home"], d["away"]))
            if r:
                matched += 1
                ok = names.referee_key(got, "I1") == names.referee_key(r[1], "I1")
                same += ok
                if not ok:
                    bad.append([d["home"], d["away"], d["referee"], got, r[1]])
        print("NAPOLI", day, art["author"], len(art["matches"]), json.dumps(bad, ensure_ascii=False))
    print("NAPOLI TOTAL", {"articulos": len(urls), "leidos": read, "con_arbitro_final": matched, "iguales": same,
                           "terminados_con_arbitro": len(real)})


def run() -> None:
    lg = os.environ.get("LIGA") or "I1"
    if lg not in CANDIDATES:
        raise SystemExit(f"Liga no preparada para el estudio: {lg}")
    if os.environ.get("MEJORAS_PARTS") == "ensayo":
        # Ensayo de la pasada completa con la liga nueva: no guarda nada y no gasta consultas de Highlightly
        from . import pipeline
        os.environ.pop("HIGHLIGHTLY_KEY", None)
        config.HORIZON_DAYS = 21
        st = pipeline.update()
        print("ENSAYO update", json.dumps({k: v for k, v in st.items() if k != "unmapped_teams"}, ensure_ascii=False))
        print("ENSAYO evaluate", pipeline.evaluate(), "predict", pipeline.predict())
        pipeline.build_site(st)
        up = json.loads((config.SITE_DATA_DIR / "upcoming.json").read_text())
        ms = [m for m in up["matches"] if m["league"] == lg]
        print("ENSAYO partidos", len(ms), "avisos", json.loads((config.SITE_DATA_DIR / "status.json").read_text())["alerts"])
        print("ENSAYO json", json.dumps(ms[:3], ensure_ascii=False))
        return
    if os.environ.get("MEJORAS_PARTS") == "napoli":
        napoli()
        return
    if os.environ.get("MEJORAS_PARTS") == "tarjetas":
        # ¿mejora las tarjetas conocer el árbitro? Con el histórico completo de la app, con y sin él
        from . import pipeline
        h = pipeline.history(lg)
        cur = config.season_start_year(dt.date.today())
        with ProcessPoolExecutor(2) as ex:
            jobs = {k: ex.submit(_metrics, x, [cur - 1, cur])
                    for k, x in (("con", h), ("sin", h.assign(ref_key=None)))}
        for s in (cur - 1, cur):
            for k, j in jobs.items():
                m = summarize([x for season, x in j.result() if season == s])
                print("TARJETAS", s, k, {x: round(m[x], 4) for x in ("n", "cards_mae", "brier_k45", "hit_k45")},
                      "cobertura", round(float(h.loc[h["season"] == s, "ref_key"].notna().mean()), 3))
        rk = h.dropna(subset=["ref_key"])
        print("ARBITROS", rk["ref_key"].value_counts().to_dict(), rk.groupby("season").size().to_dict())
        return
    with ProcessPoolExecutor(min(3, os.cpu_count() or 1)) as ex:
        res = list(ex.map(_one, [lg, "SP1", "E0"]))
    for r in res:
        print("RESULTADO", r["league"], json.dumps(r, ensure_ascii=False, default=str))
    print("FUENTES", lg, json.dumps(sources(lg, set(res[0]["teams"])), ensure_ascii=False, default=str))
