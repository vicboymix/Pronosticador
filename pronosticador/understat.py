"""xG por partido de Understat (opcional).

Understat no tiene API oficial: se lee el mismo JSON que carga su web, con muy pocas peticiones
(una por liga y temporada, con caché). Si falla, el modelo sigue funcionando con tiros a puerta.
Los datos en bruto se guardan en data/raw (no se publican).
"""
from __future__ import annotations

import codecs
import datetime as dt
import json
import logging
import os
import re
import time

import pandas as pd
import requests

from . import config, names

log = logging.getLogger(__name__)
SLUGS = {"SP1": "La_liga", "E0": "EPL"}
BASE = "https://understat.com"
UA = {"User-Agent": "Mozilla/5.0 (pronosticador personal)"}


def _cache_path(slug: str, season: int):
    return config.RAW_DIR / "understat" / f"{slug}_{season}.json"


def _fetch_season(slug: str, season: int) -> list | None:
    """Devuelve la lista de partidos ('dates') de una temporada."""
    headers = {**UA, "X-Requested-With": "XMLHttpRequest", "Referer": f"{BASE}/league/{slug}/{season}"}
    try:
        r = requests.get(f"{BASE}/getLeagueData/{slug}/{season}", headers=headers, timeout=30)
        log.info("Understat JSON %s %s: HTTP %s, %r", slug, season, r.status_code, r.text[:120])
        if r.ok and r.text.strip().startswith("{"):
            data = r.json()
            if isinstance(data.get("dates"), list):
                return data["dates"]
    except Exception as e:  # noqa: BLE001
        log.info("Understat JSON no disponible (%s), pruebo la página", e)
    try:
        r = requests.get(f"{BASE}/league/{slug}/{season}", headers=UA, timeout=30)
        r.raise_for_status()
        ev = parse_html(r.text)
        if ev is None:
            log.warning("Understat %s %s: página sin datos reconocibles (%d bytes). Pistas: %s", slug, season,
                        len(r.text), re.findall(r"(src=\"[^\"]+\"|JSON\.parse|getLeague\w*|var \w+Data|captcha|cloudflare|"
                                                r"<title>[^<]*|/main/\w+|fetch\([^)]{0,80})", r.text)[:25])
        return ev
    except Exception as e:  # noqa: BLE001
        log.warning("Understat no disponible para %s %s: %s", slug, season, e)
        return None


def parse_html(html: str) -> list | None:
    m = re.search(r"datesData\s*=\s*JSON\.parse\('(.*?)'\)", html, re.S)
    if not m:
        return None
    raw = codecs.decode(m.group(1), "unicode_escape")
    return json.loads(raw)


def load(league: str, seasons: list[int], current: int) -> list:
    slug = SLUGS.get(league)
    if not slug:
        return []
    rows = []
    for s in seasons:
        p = _cache_path(slug, s)
        fresh = p.exists() and (s < current - 1 or time.time() - p.stat().st_mtime < 12 * 3600)
        data = None
        if p.exists() and (fresh or os.environ.get("PRONOSTICADOR_OFFLINE")):
            data = json.loads(p.read_text())
        elif not os.environ.get("PRONOSTICADOR_OFFLINE"):
            data = _fetch_season(slug, s)
            if data:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(data))
                time.sleep(2)
            elif p.exists():
                data = json.loads(p.read_text())
        if data:
            rows.extend(data)
    return rows


def to_frame(events: list, known: set[str]) -> pd.DataFrame:
    out = []
    for e in events:
        if not e.get("isResult"):
            continue
        try:
            d = dt.datetime.strptime(e["datetime"], "%Y-%m-%d %H:%M:%S").date()
            out.append({
                "date": d,
                "season": config.season_start_year(d),
                "home": names.canonical_team(e["h"]["title"], e["h"].get("short_title"), known),
                "away": names.canonical_team(e["a"]["title"], e["a"].get("short_title"), known),
                "hxg": float(e["xG"]["h"]), "axg": float(e["xG"]["a"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return pd.DataFrame(out)


def attach(h: pd.DataFrame, league: str) -> pd.DataFrame:
    """Añade columnas hxg/axg al histórico (NaN donde no haya dato)."""
    h = h.copy()
    h["hxg"] = float("nan")
    h["axg"] = float("nan")
    if league not in SLUGS:
        return h
    cur = config.season_start_year(dt.date.today())
    seasons = sorted(set(int(s) for s in h["season"].unique()) | {cur})
    known = set(h["home"]) | set(h["away"])
    try:
        xf = to_frame(load(league, seasons, cur), known)
    except Exception as e:  # noqa: BLE001
        log.warning("Understat ignorado: %s", e)
        return h
    if xf.empty:
        log.warning("Understat %s: sin datos, se usan tiros a puerta", league)
        return h
    xf = xf.drop_duplicates(["season", "home", "away"], keep="last")
    m = h[["season", "home", "away"]].merge(xf[["season", "home", "away", "hxg", "axg"]],
                                            on=["season", "home", "away"], how="left")
    h["hxg"] = m["hxg"].values
    h["axg"] = m["axg"].values
    log.info("Understat %s: xG en %d de %d partidos", league, int(h["hxg"].notna().sum()), len(h))
    return h
