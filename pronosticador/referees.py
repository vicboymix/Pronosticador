"""Árbitros designados antes del partido, de fuentes oficiales y sin clave.

- LaLiga: el Comité Técnico de Árbitros publica en rfef.es un PDF con las designaciones de cada
  jornada (normalmente el jueves o el viernes anterior).
- Premier: la API pública de premierleague.com incluye el árbitro principal de cada partido en
  cuanto se anuncia (normalmente el lunes de la semana del partido).
- Serie A: apagado (NAPOLI_ENABLED). Il Napoli Online publica en un artículo los 10 árbitros de cada jornada, entre
  1 y 3 días antes, y la lectura acierta 159 de 159, pero desde el 27-12-2026 su web rechaza (403) las peticiones
  de GitHub. No se insiste ni se rodea: solo se enciende si el periódico lo autoriza.
  Sus textos tienen licencia CC BY 2.5: se guarda autor y enlace para citarlos en la web.
- Bundesliga: no se lee. La federación alemana no permite leer sus páginas con programas y el árbitro no mejora
  las tarjetas de esa liga (fuentes_study).

football-data.org (plan gratis) solo da el árbitro cuando el partido ya se ha jugado, así que sin
esto la app mostraría "Árbitro pendiente" hasta el final.
"""
from __future__ import annotations

import datetime as dt
import difflib
import html
import io
import json
import logging
import re
import time
from collections import Counter
from zoneinfo import ZoneInfo

import requests

from . import config, fdorg, names

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (pronosticador personal)"}
DIR = config.RAW_DIR / "referees"
MADRID = ZoneInfo("Europe/Madrid")
FMT = "%Y-%m-%dT%H:%M:%SZ"
DAYS_AHEAD = 8

RFEF = "https://rfef.es"
RFEF_LIST = RFEF + "/es/noticias/arbitros/designaciones"
PL_API = "https://footballapi.pulselive.com/football"
PL_HEADERS = {**UA, "Origin": "https://www.premierleague.com"}
PL_RETRY_WAITS = (5, 15, 30)   # segundos, ante cortes de red o errores del servidor


# ---------------------------------------------------------------- LaLiga (RFEF)

_MATCH_RE = re.compile(r"^\s*(\d{2}-\d{2}-\d{4})\s+(.+?)\s+(\d{1,2}:\d{2})\s*$")
_REF_RE = re.compile(r"^\s*[ÁA]rbitro:\s*(.+?)(?:\s+4\s*º\s*[ÁA]rbitro:.*)?$")


def parse_rfef_text(text: str) -> list[dict]:
    """Texto de un PDF de designaciones -> [{kickoff_utc, teams, referee}]."""
    out, cur = [], None
    for line in text.splitlines():
        m = _MATCH_RE.match(line)
        if m:
            day, teams, hm = m.groups()
            local = dt.datetime.strptime(f"{day} {hm}", "%d-%m-%Y %H:%M").replace(tzinfo=MADRID)
            cur = {"kickoff_utc": local.astimezone(dt.timezone.utc).strftime(FMT), "teams": teams, "referee": None}
            out.append(cur)
            continue
        r = _REF_RE.match(line)
        if r and cur is not None and cur["referee"] is None:
            cur["referee"] = r.group(1).strip()
    return [x for x in out if x["referee"]]


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)


def _rfef_designations() -> list[dict]:
    """Designaciones de Primera de los artículos recientes de rfef.es (con caché por artículo)."""
    cache_p = DIR / "rfef_articles.json"
    cache = json.loads(cache_p.read_text()) if cache_p.exists() else {}
    listing = requests.get(RFEF_LIST, headers=UA, timeout=30).text
    arts = sorted(set(re.findall(r'href="(/es/noticias/designaciones[^"#?]*)"', listing)))
    out = []
    for a in arts:
        if a not in cache:
            page = requests.get(RFEF + a, headers=UA, timeout=30).text
            pdfs = sorted(set(re.findall(r'href="(/sites/default/files/[^"]*1a_division_masculina[^"]*\.pdf)[^"]*"',
                                         page, flags=re.I)))
            items = []
            for pdf in pdfs:
                r = requests.get(RFEF + pdf, headers=UA, timeout=60)
                r.raise_for_status()
                items += parse_rfef_text(_pdf_text(r.content))
            if not pdfs:
                continue  # artículo de otra categoría (o aún sin PDF): no se guarda y se mira en la próxima pasada
            cache[a] = items
        out += cache[a]
    DIR.mkdir(parents=True, exist_ok=True)
    cache_p.write_text(json.dumps(cache, ensure_ascii=False))
    return out


def full_referee_name(short: str, known: list[str]) -> str:
    """'César Soto' -> 'César Soto Grado' si ya lo tenemos con el nombre completo (el más usado)."""
    toks = names.strip_accents(short).lower().split()
    if not toks:
        return short
    counts = Counter(known)

    def tk(n):
        return names.strip_accents(n).lower().split()

    # mismo nombre de pila y mismo apellido: se elige la grafía más usada en el histórico,
    # que es la que conoce el modelo de tarjetas
    cands = [n for n in counts if tk(n) and tk(n)[0] == toks[0] and toks[-1] in tk(n)]
    return max(cands, key=lambda n: counts[n]) if cands else short


def _pick(cands, teams_text: str):
    if len(cands) == 1:
        return cands[0]
    if not cands:
        return None
    t = names.norm(teams_text)
    return max(cands, key=lambda m: difflib.SequenceMatcher(None, t, names.norm(f"{m['home']} {m['away']}")).ratio())


def sync_rfef(con, now: dt.datetime) -> int:
    pending = con.execute("SELECT * FROM matches WHERE league='SP1' AND referee IS NULL AND kickoff_utc > ? "
                          "AND kickoff_utc < ?", (now.strftime(FMT), (now + dt.timedelta(days=DAYS_AHEAD)).strftime(FMT))
                          ).fetchall()
    if not pending:
        return 0
    known = [r[0] for r in con.execute("SELECT referee FROM matches WHERE league='SP1' AND referee IS NOT NULL")]
    n = 0
    for d in _rfef_designations():
        m = _pick([p for p in pending if p["kickoff_utc"] == d["kickoff_utc"]], d["teams"])
        if m is None:
            continue
        ref = full_referee_name(d["referee"], known)
        con.execute("UPDATE matches SET referee=?, referee_source='rfef' WHERE match_key=? AND referee IS NULL",
                    (ref, m["match_key"]))
        pending = [p for p in pending if p["match_key"] != m["match_key"]]
        n += 1
    return n


# ---------------------------------------------------------------- Premier (premierleague.com)

def _pl_get(path: str, params: dict | None = None) -> dict:
    """JSON de la API de la Premier; si falla la red o el servidor, reintenta tras cada espera de PL_RETRY_WAITS.

    Un 4xx no se reintenta: la API responde 401 casi siempre que GitHub ejecuta la pasada en una máquina de
    Amazon (regiones us-east-1, us-west-2), y repetir desde la misma no sirve. La pasada siguiente suele tocar en otra.
    """
    for wait in (*PL_RETRY_WAITS, None):
        try:
            r = requests.get(f"{PL_API}/{path}", headers=PL_HEADERS, timeout=30, params=params)
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            if wait is None or (e.response is not None and e.response.status_code < 500):
                raise
            log.info("Premier: %s; se reintenta en %s s", e, wait)
            time.sleep(wait)


def _pl_upcoming() -> list[dict]:
    return _pl_get("fixtures", {"comps": 1, "page": 0, "pageSize": 40, "sort": "asc", "statuses": "U,L"}
                   ).get("content", [])


def _pl_referee(fid) -> str | None:
    for o in _pl_get(f"fixtures/{int(fid)}").get("matchOfficials") or []:
        if o.get("role") == "MAIN":
            return ((o.get("name") or {}).get("display") or "").strip() or None
    return None


def sync_premier(con, now: dt.datetime) -> int:
    pending = con.execute("SELECT * FROM matches WHERE league='E0' AND referee IS NULL AND kickoff_utc > ? "
                          "AND kickoff_utc < ?", (now.strftime(FMT), (now + dt.timedelta(days=DAYS_AHEAD)).strftime(FMT))
                          ).fetchall()
    if not pending:
        return 0
    known = {r[0] for r in con.execute("SELECT DISTINCT home FROM matches WHERE league='E0'")}
    by_teams = {(p["home"], p["away"]): p for p in pending}
    n = 0
    for f in _pl_upcoming():
        teams = [((t.get("team") or {}).get("name"), (t.get("team") or {}).get("shortName")) for t in f.get("teams", [])]
        if len(teams) != 2:
            continue
        home, away = (names.match_known(nm, sh, known) for nm, sh in teams)
        m = by_teams.get((home, away))
        if m is None:
            continue
        ref = _pl_referee(f["id"])
        if ref:
            con.execute("UPDATE matches SET referee=?, referee_source='premierleague.com' "
                        "WHERE match_key=? AND referee IS NULL", (ref, m["match_key"]))
            n += 1
    return n


# ---------------------------------------------------------------- Serie A (Il Napoli Online)

NAPOLI = "https://www.ilnapolionline.com"
NAPOLI_SOURCE = "ilnapolionline"
NAPOLI_ENABLED = False
# Apellidos que football-data.org escribe de otra forma ("Maria Caputi")
NAP_SURNAMES = {"ferrieri caputi": "caputi"}
NAP_PAUSE = 3      # segundos entre peticiones: con muchas seguidas responde 429
NAP_EVERY_H = 6    # una lectura cada 6 h como mucho: los árbitros salen entre 1 y 3 días antes
NAP_BLOCK_H = 24   # si responde 403 o 429 no se vuelve a preguntar en un día
# Mapas del sitio y no su buscador ni su API: robots.txt no permite estos últimos
_NAP_SLUG = re.compile(r"/(\d{4})/(\d{2})/(\d{2})/(?=[^/]*serie-a(?:-|/))(?=[^/]*arbitr)(?=[^/]*designa)(?=[^/]*giornata)[^/]+/$")
_NAP_WHEN = re.compile(r"\s+(?:luned|marted|mercoled|gioved|venerd|sabato|domenica|ore\b|h\.|\d).*$", re.I)
_NAP_ASSIST = re.compile(r"^(?:IV|VAR|AVAR|Assistenti)\b", re.I)


def _nap_wait(now: dt.datetime) -> str | None:
    """Motivo para no preguntar ahora: ya se leyó hace poco o la web ha pedido parar."""
    p = DIR / "ilnapolionline.json"
    st = json.loads(p.read_text()) if p.exists() else {}
    if st.get("blocked_until", "") > now.strftime(FMT):
        return "blocked"
    if st.get("last", "") > (now - dt.timedelta(hours=NAP_EVERY_H)).strftime(FMT):
        return "recent"
    return None


def _nap_note(now: dt.datetime, blocked: bool) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    until = (now + dt.timedelta(hours=NAP_BLOCK_H)).strftime(FMT) if blocked else ""
    (DIR / "ilnapolionline.json").write_text(json.dumps({"last": now.strftime(FMT), "blocked_until": until}))


def _nap_get(url: str) -> str:
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return r.text


def napoli_articles(now: dt.datetime, days: int = DAYS_AHEAD) -> list[str]:
    """Artículos recientes con las designaciones de una jornada de la Serie A, del más antiguo al más nuevo."""
    index = re.findall(r"<loc>\s*([^<\s]*/post-sitemap(\d*)\.xml)", _nap_get(f"{NAPOLI}/sitemap_index.xml"))
    if not index:
        raise ValueError("Il Napoli Online: el mapa del sitio no trae artículos")
    out = set()
    since = (now - dt.timedelta(days=days)).strftime("%Y/%m/%d")
    # el más nuevo; si acaba de empezar y no llega a los días que se buscan, también el anterior
    for url, _ in sorted(index, key=lambda x: int(x[1] or 1), reverse=True)[:2]:
        time.sleep(NAP_PAUSE)
        locs = re.findall(r"<loc>\s*([^<\s]+)", _nap_get(url))
        for loc in locs:
            m = _NAP_SLUG.search(loc)
            if m and loc.startswith(NAPOLI + "/") and \
                    0 <= (now.date() - dt.date(*map(int, m.groups()))).days <= days:
                out.add(loc)
        posted = [m.group(1) for m in (re.search(r"/(\d{4}/\d\d/\d\d)/", x) for x in locs) if m]
        if posted and min(posted) <= since:
            break
    return sorted(out)


def parse_napoli(page: str, teams: set[str]) -> dict:
    """Artículo -> {author, matches: [{home, away, referee}]}.

    Cada partido empieza por "LOCAL – VISITANTE" y el árbitro es la primera persona que se nombra: "Arbitro: Guida"
    o una línea en mayúsculas ("DI BELLO"), siempre antes de los asistentes. Lo que no encaja se descarta.
    """
    author = re.search(r'"author":\s*\{"name":\s*"([^"]+)"', page)
    start = re.search(r'<div[^>]*class="[^"]*entry-content[^"]*"[^>]*>', page)
    body = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page[start.end():] if start else "")
    lines = [re.sub(r"\s+", " ", x).strip() for x in html.unescape(re.sub(r"<[^>]+>", "\n", body)).splitlines()]
    out, cur = [], None
    for ln in (x for x in lines if x):
        parts = [p.strip() for p in re.split(r"\s*[–—-]\s*", ln)]
        if len(parts) >= 2:
            home, away = (names.match_known(_NAP_WHEN.sub("", p), None, teams) for p in parts[:2])
            if home and away and home != away:
                cur = {"home": home, "away": away, "referee": None}
                out.append(cur)
                continue
        if cur is None or cur["referee"]:
            continue
        if _NAP_ASSIST.match(ln) or (len(parts) == 2 and ln == ln.upper() and not re.search(r"\d", ln)):
            cur = None      # ya van los asistentes y no se ha visto al árbitro: mejor ninguno que uno equivocado
            continue
        m = re.match(r"^Arbitro\s*:\s*(.+)$", ln, re.I)
        name = re.sub(r"\s*\(.*$", "", m.group(1) if m else ln).strip()
        if name and not re.search(r"\d", name) and len(name.split()) <= 4 and (m or (name == name.upper() and len(name) > 2)):
            cur["referee"] = name
    return {"author": html.unescape(author.group(1)) if author else None, "matches": [x for x in out if x["referee"]]}


def referee_from_surname(raw: str, known: list[str]) -> str:
    """'DI BELLO' -> 'Marco Di Bello' y 'SACCHI J.L.' -> 'Juan Luca Sacchi', si solo puede ser uno del historial.

    Si no se conoce o hay dos posibles, se deja el apellido: se muestra, pero no cambia el pronóstico.
    """
    toks = names.strip_accents(raw).lower().replace("'", " ").split()
    initials = "".join(re.sub(r"[^a-z]", "", t) for t in toks if "." in t)
    surname = [t for t in toks if "." not in t]
    surname = NAP_SURNAMES.get(" ".join(surname), " ".join(surname)).split()
    if not surname:
        return raw.title()
    counts = Counter(known)

    def tk(n):
        return names.strip_accents(n).lower().replace("'", " ").split()

    cands = [n for n in counts if len(tk(n)) > len(surname) and tk(n)[-len(surname):] == surname
             and (not initials or tk(n)[0][0] == initials[0])]
    if len({tk(n)[0] for n in cands}) != 1:
        return raw.title()
    return max(cands, key=lambda n: (counts[n], n))


def sync_napoli(con, now: dt.datetime) -> int:
    pending = con.execute("SELECT * FROM matches WHERE league='I1' AND referee IS NULL AND kickoff_utc > ? "
                          "AND kickoff_utc < ?", (now.strftime(FMT), (now + dt.timedelta(days=5)).strftime(FMT))
                          ).fetchall()
    if not pending:
        return 0
    wait = _nap_wait(now)
    if wait == "blocked":
        raise ValueError("Il Napoli Online ha rechazado la lectura; se espera un día para volver a preguntar")
    if wait:
        return 0
    teams = {r[0] for r in con.execute("SELECT home FROM matches WHERE league='I1' "
                                      "UNION SELECT away FROM matches WHERE league='I1'")}
    known = [r[0] for r in con.execute("SELECT referee FROM matches WHERE league='I1' AND referee IS NOT NULL "
                                       "AND referee_source='football-data.org'")]
    meta, cur = config.LEAGUES["I1"], config.season_start_year(now.date())
    known += [r["referee"] for r in fdorg.past_referees("I1", meta["fdorg"],
                                                        [cur - k for k in range(1, meta["past_referees"] + 1)])]
    by_teams = {(p["home"], p["away"]): p for p in pending}
    found = {}
    try:
        pages = []
        for url in napoli_articles(now):
            time.sleep(NAP_PAUSE)
            pages.append((url, _nap_get(url)))
    except requests.HTTPError as e:
        _nap_note(now, e.response is not None and e.response.status_code in (403, 429))
        raise
    _nap_note(now, False)
    for url, page in pages:
        art = parse_napoli(page, teams)
        for d in art["matches"]:
            if (d["home"], d["away"]) in by_teams:      # si hay dos artículos, vale el más nuevo
                found[d["home"], d["away"]] = (referee_from_surname(d["referee"], known),
                                               {"source": "Il Napoli Online", "author": art["author"], "url": url})
    for k, (ref, credit) in found.items():
        con.execute("UPDATE matches SET referee=?, referee_source=?, referee_credit=? WHERE match_key=? "
                    "AND referee IS NULL", (ref, NAPOLI_SOURCE, json.dumps(credit, ensure_ascii=False),
                                            by_teams[k]["match_key"]))
    return len(found)


def sync(con) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    out = {}
    for name, fn in (("SP1", sync_rfef), ("E0", sync_premier),
                     *([("I1", sync_napoli)] if NAPOLI_ENABLED else [])):
        try:
            out[name] = fn(con, now)
        except Exception as e:  # noqa: BLE001
            log.warning("Árbitros %s: %s", name, e)
            out[name] = f"error: {str(e)[:150]}"
    return out
