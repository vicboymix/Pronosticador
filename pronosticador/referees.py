"""Árbitros designados antes del partido, de fuentes oficiales y sin clave.

- LaLiga: el Comité Técnico de Árbitros publica en rfef.es un PDF con las designaciones de cada
  jornada (normalmente el jueves o el viernes anterior).
- Premier: lo da Highlightly alrededor de un día antes (ver highlightly.sync). La API pública de premierleague.com
  no lo trae hasta ~1 h antes, aunque se anuncie días antes en su web: queda de respaldo y corrige los cambios.
- Serie A: lo da Highlightly uno o dos días antes del partido (ver highlightly.sync). Il Napoli Online rechaza las lecturas
  desde GitHub (403) y Sportivo24 pide a veces una comprobación de navegador: no se leen.
- Bundesliga: no se lee. La federación alemana no permite leer sus páginas con programas y el árbitro no mejora
  las tarjetas de esa liga (fuentes_study).

football-data.org (plan gratis) solo da el árbitro cuando el partido ya se ha jugado, así que sin
esto la app mostraría "Árbitro pendiente" hasta el final.
"""
from __future__ import annotations

import datetime as dt
import difflib
import io
import json
import logging
import re
import time
from collections import Counter
from zoneinfo import ZoneInfo

import requests

from . import config, names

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
    pending = con.execute("SELECT * FROM matches WHERE league='E0' AND (referee IS NULL OR "
                          "referee_source='highlightly') AND kickoff_utc > ? "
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
        # el que ya puso Highlightly solo se toca si han cambiado de árbitro
        if ref and not (m["referee"] and same_english(ref, m["referee"])):
            con.execute("UPDATE matches SET referee=?, referee_source='premierleague.com' WHERE match_key=?",
                        (ref, m["match_key"]))
            n += 1
    return n


# ---------------------------------------------------------------- Serie A

# Apellidos que football-data.org escribe de otra forma ("Maria Caputi")
SURNAMES = {"ferrieri caputi": "caputi"}


def referee_from_surname(raw: str, known: list[str]) -> str:
    """'DI BELLO' -> 'Marco Di Bello' y 'SACCHI J.L.' -> 'Juan Luca Sacchi', si solo puede ser uno del historial.

    Si no se conoce o hay dos posibles, se deja el apellido: se muestra, pero no cambia el pronóstico.
    """
    toks = names.strip_accents(raw).lower().replace("'", " ").split()
    initials = "".join(re.sub(r"[^a-z]", "", t) for t in toks if "." in t)
    surname = [t for t in toks if "." not in t]
    surname = SURNAMES.get(" ".join(surname), " ".join(surname)).split()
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


def italian_referee(raw: str, known: list[str]) -> str:
    """'Rapuano, Andrea' (Highlightly) -> 'Antonio Rapuano', como está en el historial. Si no es de los conocidos,
    se queda tal cual."""
    last, _, first = (x.strip() for x in raw.partition(","))
    if first:
        got = referee_from_surname(f"{last} {first[0]}.", known)
        return got if got in known else f"{first} {last}"
    return raw.strip()


# Nombres de pila que Highlightly escribe enteros y el historial, abreviados con otra inicial
NICKNAMES = {"anthony": "tony", "robert": "bobby", "william": "billy"}


def same_english(a: str, b: str) -> bool:
    """¿El mismo árbitro? 'Christopher Kavanagh' y 'Chris Kavanagh' sí; 'Lewis Smith' y 'Joshua Smith' no."""
    ta, tb = (names.strip_accents(x).lower().replace(".", " ").split() for x in (a, b))
    if not ta or not tb or ta[-1] != tb[-1]:
        return False
    return ta[0][0] == tb[0][0] or NICKNAMES.get(ta[0]) == tb[0] or NICKNAMES.get(tb[0]) == ta[0]


def english_referee(raw: str, known: list[str]) -> str:
    """'Kavanagh, Christopher' (Highlightly) -> 'Chris Kavanagh', como está en el historial. Si no es de los
    conocidos o hay dos posibles, se queda con el nombre recibido."""
    last, _, first = (x.strip() for x in raw.partition(","))
    name = f"{first} {last}".strip()
    counts = Counter(k for k in known if same_english(name, k))
    exact = [k for k in counts if k.lower() == name.lower()]
    return exact[0] if exact else next(iter(counts)) if len(counts) == 1 else name


def sync(con) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    out = {}
    for name, fn in (("SP1", sync_rfef), ("E0", sync_premier)):
        try:
            out[name] = fn(con, now)
        except Exception as e:  # noqa: BLE001
            log.warning("Árbitros %s: %s", name, e)
            out[name] = f"error: {str(e)[:150]}"
    return out
