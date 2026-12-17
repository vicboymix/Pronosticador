"""Cliente mínimo de football-data.org (plan gratuito: 10 peticiones/minuto)."""
from __future__ import annotations

import logging
import time

import requests

from . import config

log = logging.getLogger(__name__)
API = "https://api.football-data.org/v4"
_last_call = 0.0


def _get(path: str, params: dict | None = None) -> dict | None:
    global _last_call
    if not config.FDORG_TOKEN:
        return None
    for attempt in range(3):
        wait = 6.5 - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
        try:
            r = requests.get(f"{API}{path}", params=params,
                             headers={"X-Auth-Token": config.FDORG_TOKEN}, timeout=30)
            if r.status_code == 429:
                time.sleep(30)
                continue
            if r.status_code in (401, 403):
                log.error("football-data.org rechaza la clave o la competición (%s): %s",
                          r.status_code, r.text[:200])
                return None
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            log.warning("football-data.org %s falló (%s), intento %d", path, e, attempt + 1)
            time.sleep(5)
    return None


def competition_matches(code: str, season: int | None = None) -> list[dict]:
    params = {"season": season} if season else None
    data = _get(f"/competitions/{code}/matches", params)
    if not data:
        return []
    out = []
    for m in data.get("matches", []):
        refs = [r.get("name") for r in (m.get("referees") or []) if r.get("type") in (None, "REFEREE")]
        ft = (m.get("score") or {}).get("fullTime") or {}
        out.append({
            "fd_id": m.get("id"),
            "utc": m.get("utcDate"),
            "status": m.get("status"),
            "matchday": m.get("matchday"),
            "stage": m.get("stage"),
            "home_id": (m.get("homeTeam") or {}).get("id"),
            "away_id": (m.get("awayTeam") or {}).get("id"),
            "home_name": (m.get("homeTeam") or {}).get("name"),
            "away_name": (m.get("awayTeam") or {}).get("name"),
            "home_short": (m.get("homeTeam") or {}).get("shortName"),
            "away_short": (m.get("awayTeam") or {}).get("shortName"),
            "hg": ft.get("home"),
            "ag": ft.get("away"),
            "ht_h": ((m.get("score") or {}).get("halfTime") or {}).get("home"),
            "ht_a": ((m.get("score") or {}).get("halfTime") or {}).get("away"),
            "referee": refs[0] if refs else None,
        })
    return out


def competition_teams(code: str) -> list[dict]:
    data = _get(f"/competitions/{code}/teams")
    if not data:
        return []
    return [{"id": t.get("id"), "name": t.get("name"), "short": t.get("shortName")} for t in data.get("teams", [])]
