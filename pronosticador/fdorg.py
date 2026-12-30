"""Cliente mínimo de football-data.org (plan gratuito: 10 peticiones/minuto)."""
from __future__ import annotations

import json
import logging
import time

import requests

from . import config

log = logging.getLogger(__name__)
API = "https://api.football-data.org/v4"
_last_call = 0.0
# Sus errores 500 vienen a rachas de alrededor de un minuto: se espera cada vez más entre intentos. El tope es
# para toda la pasada, así una caída larga no la retrasa varios minutos por cada competición.
RETRY_WAITS = (5, 15, 40)
_wait_left = 240.0
# Competiciones cuya última petición falló (una lista vacía puede ser también que aún no haya calendario)
FAILED: set[str] = set()


def _pause(seconds: float) -> bool:
    """Espera antes de reintentar; False si ya se ha gastado el tope de la pasada."""
    global _wait_left
    if seconds > _wait_left:
        return False
    _wait_left -= seconds
    time.sleep(seconds)
    return True


def _get(path: str, params: dict | None = None) -> dict | None:
    global _last_call
    if not config.FDORG_TOKEN:
        return None
    for attempt, pause in enumerate((*RETRY_WAITS, None)):
        wait = 6.5 - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
        try:
            r = requests.get(f"{API}{path}", params=params,
                             headers={"X-Auth-Token": config.FDORG_TOKEN}, timeout=30)
            if r.status_code == 429 and pause is not None:
                pause = max(pause, 30)
            if r.status_code in (401, 403):
                log.error("football-data.org rechaza la clave o la competición (%s): %s",
                          r.status_code, r.text[:200])
                return None
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            log.warning("football-data.org %s falló (%s), intento %d", path, e, attempt + 1)
        if pause is None or not _pause(pause):
            break
    return None


def competition_matches(code: str, season: int | None = None) -> list[dict]:
    params = {"season": season} if season else None
    data = _get(f"/competitions/{code}/matches", params)
    if data is None:
        FAILED.add(code)
        return []
    FAILED.discard(code)
    out = []
    for m in data.get("matches", []):
        refs = [r.get("name") for r in (m.get("referees") or []) if r.get("type") in (None, "REFEREE")]
        score = m.get("score") or {}
        # Con prórroga o penaltis, fullTime los incluye; los mercados se pronostican a 90 minutos
        extra = score.get("duration") in ("EXTRA_TIME", "PENALTY_SHOOTOUT")
        ft = score.get("regularTime" if extra else "fullTime") or {}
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
            "extra_time": extra,
            "hg": ft.get("home"),
            "ag": ft.get("away"),
            "ht_h": ((m.get("score") or {}).get("halfTime") or {}).get("home"),
            "ht_a": ((m.get("score") or {}).get("halfTime") or {}).get("away"),
            "referee": refs[0] if refs else None,
        })
    return out


def past_referees(league: str, code: str, seasons: list[int]) -> list[dict]:
    """Árbitros de temporadas ya terminadas, para ligas cuyo CSV no los trae. Se piden una vez y quedan en data/raw."""
    out = []
    for s in seasons:
        p = config.RAW_DIR / "fdorg_referees" / f"{league}_{s}.json"
        if p.exists():
            out += json.loads(p.read_text())
            continue
        ms = [m for m in competition_matches(code, s) if m["status"] in ("FINISHED", "AWARDED")]
        rows = [{"season": s, "home": m["home_name"], "home_short": m["home_short"], "away": m["away_name"],
                 "away_short": m["away_short"], "referee": m["referee"]} for m in ms if m["referee"]]
        if rows:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(rows, ensure_ascii=False))
        out += rows
    return out


def competition_teams(code: str) -> list[dict]:
    data = _get(f"/competitions/{code}/teams")
    if not data:
        return []
    return [{"id": t.get("id"), "name": t.get("name"), "short": t.get("shortName")} for t in data.get("teams", [])]
