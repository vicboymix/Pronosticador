"""Cuotas de las casas de apuestas.

Proveedores (se pueden añadir más, p. ej. uno de pago, implementando `fetch()`):
- The Odds API (plan gratis, 500 créditos/mes): 1X2 y más/menos de varias casas europeas, con nombre
  de la casa. Clave en ODDS_API_KEY.
- football-data.co.uk (fixtures.csv, sin clave): mejor cuota y media del mercado de 1X2 y más/menos 2,5
  para los partidos de la semana. Sin nombre de casa.

Solo se guarda un resumen por selección (mejor cuota, casa, media, Pinnacle, nº de casas).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import statistics
import time

import requests

from . import config, db, fdcouk, names

log = logging.getLogger(__name__)
SPORTS = {"SP1": "soccer_spain_la_liga", "E0": "soccer_epl", "CL": "soccer_uefa_champs_league"}
REFRESH_HOURS = 12
STATE = config.RAW_DIR / "odds_state.json"


def _key() -> str:
    return os.environ.get("ODDS_API_KEY", "").strip()


def _state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def _save_state(s: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s))


# Las bolsas de apuestas cobran comisión sobre la ganancia: su cuota real es menor que la anunciada.
EXCHANGE_COMMISSION = {"betfair_ex_eu": 0.05, "betfair_ex_uk": 0.05, "matchbook": 0.02, "smarkets": 0.02}


def net_price(price: float, commission: float) -> float:
    return 1 + (price - 1) * (1 - commission)


def _summarize(prices: dict[str, float]) -> dict:
    """prices: casa -> cuota."""
    if not prices:
        return {}
    book, best = max(prices.items(), key=lambda kv: kv[1])
    return {"best": best, "best_book": book, "avg": statistics.mean(prices.values()),
            "pinnacle": prices.get("Pinnacle"), "n_books": len(prices)}


class TheOddsAPI:
    name = "The Odds API"

    def fetch(self, league: str) -> list[dict] | None:
        if not _key() or league not in SPORTS:
            return None
        try:
            r = requests.get(f"https://api.the-odds-api.com/v4/sports/{SPORTS[league]}/odds",
                             params={"apiKey": _key(), "regions": "eu", "markets": "h2h,totals",
                                     "oddsFormat": "decimal", "dateFormat": "iso"}, timeout=30)
            log.info("The Odds API %s: HTTP %s, créditos restantes %s", league, r.status_code,
                     r.headers.get("x-requests-remaining"))
            if r.status_code in (401, 422, 429):
                return None
            r.raise_for_status()
            events = r.json()
        except Exception as e:  # noqa: BLE001
            log.warning("The Odds API %s falló: %s", league, e)
            return None
        out = []
        for ev in events:
            sel: dict[tuple, dict[str, float]] = {}
            for bk in ev.get("bookmakers", []):
                title = bk.get("title") or bk.get("key")
                comm = EXCHANGE_COMMISSION.get(bk.get("key", ""), 0.0)
                if comm:
                    title = f"{title} (bolsa, neto de comisión)"
                for mk in bk.get("markets", []):
                    for oc in mk.get("outcomes", []):
                        if mk["key"] == "h2h":
                            s = "home" if oc["name"] == ev["home_team"] else "away" if oc["name"] == ev["away_team"] else "draw"
                            k = ("1x2", s, None)
                        elif mk["key"] == "totals" and oc.get("point") is not None:
                            k = ("totals", oc["name"].lower(), float(oc["point"]))
                        else:
                            continue
                        sel.setdefault(k, {})[title] = round(net_price(float(oc["price"]), comm), 3)
            out.append({"utc": ev["commence_time"], "home": ev["home_team"], "away": ev["away_team"],
                        "offers": [{"market": m, "selection": s, "line": l, **_summarize(p)}
                                   for (m, s, l), p in sel.items()]})
        return out


class FootballDataFixtures:
    name = "football-data.co.uk"

    def fetch(self, league: str) -> list[dict] | None:
        try:
            fx = fdcouk.load_fixtures()
        except Exception as e:  # noqa: BLE001
            log.warning("fixtures.csv: %s", e)
            return None
        if fx.empty:
            return []
        fx = fx[fx["league"] == league]
        out = []
        for r in fx.to_dict("records"):
            offers = []
            for sel, mk, av in (("home", "m_h", "o_h"), ("draw", "m_d", "o_d"), ("away", "m_a", "o_a")):
                if r.get(mk) == r.get(mk) and r.get(mk):
                    offers.append({"market": "1x2", "selection": sel, "line": None, "best": r[mk],
                                   "best_book": "mejor del mercado", "avg": r.get(av), "pinnacle": None, "n_books": None})
            for sel, mk, av in (("over", "m_o25", "a_o25"), ("under", "m_u25", "a_u25")):
                if r.get(mk) == r.get(mk) and r.get(mk):
                    offers.append({"market": "totals", "selection": sel, "line": 2.5, "best": r[mk],
                                   "best_book": "mejor del mercado", "avg": r.get(av), "pinnacle": None, "n_books": None})
            out.append({"utc": f"{r['date']}T12:00:00Z", "home": r["home"], "away": r["away"], "offers": offers})
        return out


PROVIDERS = [TheOddsAPI(), FootballDataFixtures()]


def sync(con) -> dict:
    """Actualiza la tabla odds con el proveedor disponible (primero el de más casas)."""
    state = _state()
    now = time.time()
    stats = {}
    upcoming = {r[0] for r in con.execute(
        "SELECT league FROM matches WHERE kickoff_utc > ? AND kickoff_utc < ?",
        (db.now_utc(), (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")))}
    for league in list(config.LEAGUES) + list(config.CUPS):
        if league not in upcoming:
            continue
        known = {r[0] for r in con.execute("SELECT home FROM matches WHERE league=? UNION "
                                           "SELECT away FROM matches WHERE league=?", (league, league))}
        for prov in PROVIDERS:
            sk = f"v2:{prov.name}:{league}"
            if prov.name == "The Odds API" and now - state.get(sk, 0) < REFRESH_HOURS * 3600:
                stats[league] = "reciente"
                break
            events = prov.fetch(league)
            if events is None:
                continue
            state[sk] = now
            n = 0
            for ev in events:
                home = names.match_known(ev["home"], None, known)
                away = names.match_known(ev["away"], None, known)
                if not home or not away:
                    log.info("Cuotas sin emparejar (%s): %s - %s", league, ev["home"], ev["away"])
                    continue
                m = con.execute("SELECT match_key, kickoff_utc FROM matches WHERE league=? AND home=? AND away=? "
                                "AND kickoff_utc > ?", (league, home, away, db.now_utc())).fetchone()
                if not m:
                    continue
                for o in ev["offers"]:
                    if not o.get("best"):
                        continue
                    con.execute("INSERT OR REPLACE INTO odds(match_key, market, selection, line, best, best_book, avg, "
                                "pinnacle, n_books, source, taken_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                (m["match_key"], o["market"], o["selection"], o["line"] if o["line"] is not None else -1,
                                 round(o["best"], 3), o["best_book"], round(o["avg"], 3) if o.get("avg") else None,
                                 o.get("pinnacle"), o.get("n_books"), prov.name, db.now_utc()))
                n += 1
            stats[league] = f"{prov.name}: {n} partidos"
            if n:
                break
    _save_state(state)
    return stats


def offers_for(con, match_key: str) -> list[dict]:
    rows = con.execute("SELECT * FROM odds WHERE match_key=?", (match_key,)).fetchall()
    return [{"market": r["market"], "selection": r["selection"], "line": None if r["line"] == -1 else r["line"],
             "best": r["best"], "best_book": r["best_book"], "avg": r["avg"], "pinnacle": r["pinnacle"],
             "n_books": r["n_books"], "source": r["source"], "taken_at": r["taken_at"]} for r in rows]
