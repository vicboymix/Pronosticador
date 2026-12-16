"""Bajas de la Premier League desde la API pública del Fantasy oficial (fantasy.premierleague.com).

El Fantasy solo marca a un jugador cuando el club, el jugador o el entrenador lo confirman, así que
es una fuente fiable de lesiones y sanciones. No requiere clave.
"""
from __future__ import annotations

import datetime as dt
import logging
import math

import requests

from . import names

log = logging.getLogger(__name__)
URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
POS = {1: "Portero", 2: "Defensa", 3: "Centrocampista", 4: "Delantero"}
BETA = 0.6          # parte del peso ofensivo que no cubre el sustituto
NEWS_DECAY_DAYS = 21  # una baja antigua ya está reflejada en los resultados recientes
FLOOR = 0.75


def fetch(known: set[str]) -> list[dict]:
    try:
        r = requests.get(URL, timeout=30, headers={"User-Agent": "pronosticador-personal/1.0"})
        r.raise_for_status()
        data = r.json()
    except Exception as e:  # noqa: BLE001
        log.warning("FPL no disponible: %s", e)
        return []
    teams = {t["id"]: names.canonical_team(t["name"], t.get("short_name"), known) for t in data.get("teams", [])}
    xgi_tot: dict[int, float] = {}
    for p in data.get("elements", []):
        xgi_tot[p["team"]] = xgi_tot.get(p["team"], 0.0) + _f(p.get("expected_goal_involvements"))
    out = []
    for p in data.get("elements", []):
        st = p.get("status")
        if st in ("a", "u", "n"):   # disponible, ya no está en el club, o cedido
            continue
        chance = p.get("chance_of_playing_next_round")
        if chance is None:
            chance = 50 if st == "d" else 0
        share = _f(p.get("expected_goal_involvements")) / max(xgi_tot.get(p["team"], 0.0), 1e-6)
        out.append({
            "team": teams.get(p["team"], str(p["team"])),
            "player": p.get("web_name") or p.get("second_name"),
            "position": POS.get(p.get("element_type"), ""),
            "status": {"d": "duda", "i": "lesionado", "s": "sancionado"}.get(st, st),
            "chance": int(chance),
            "news": p.get("news") or "",
            "share": round(share, 4),
            "news_added": p.get("news_added"),
        })
    return out


def age_days(news_added: str | None, now: dt.datetime | None = None) -> float | None:
    if not news_added:
        return None
    try:
        t = dt.datetime.fromisoformat(str(news_added).replace("Z", "+00:00"))
    except ValueError:
        return None
    now = now or dt.datetime.now(dt.timezone.utc)
    return max((now - t).total_seconds() / 86400, 0.0)


def attack_factor(rows: list[dict]) -> float:
    """Factor multiplicativo sobre el ataque del equipo por sus bajas."""
    lost = 0.0
    for r in rows:
        u = 1 - r["chance"] / 100
        age = r["age_days"] if "age_days" in r else age_days(r.get("news_added"))
        recency = math.exp(-age / NEWS_DECAY_DAYS) if age is not None else 0.5
        lost += u * r["share"] * recency
    return max(FLOOR, 1 - BETA * lost)


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0
