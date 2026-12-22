"""Árbitros designados antes del partido, de fuentes oficiales y sin clave.

- LaLiga: el Comité Técnico de Árbitros publica en rfef.es un PDF con las designaciones de cada
  jornada (normalmente el jueves o el viernes anterior).
- Premier: la API pública de premierleague.com incluye el árbitro principal de cada partido en
  cuanto se anuncia (normalmente el lunes de la semana del partido).
- Bundesliga: la página de designaciones del Datencenter de la federación alemana (DFB). Solo lista las
  próximas; en los parones aparece vacía.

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
DFB_URL = "https://datencenter.dfb.de/global_referee_schedule"
PL_API = "https://footballapi.pulselive.com/football"
PL_HEADERS = {**UA, "Origin": "https://www.premierleague.com"}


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

def _pl_upcoming() -> list[dict]:
    r = requests.get(f"{PL_API}/fixtures", headers=PL_HEADERS, timeout=30,
                     params={"comps": 1, "page": 0, "pageSize": 40, "sort": "asc", "statuses": "U,L"})
    r.raise_for_status()
    return r.json().get("content", [])


def _pl_referee(fid) -> str | None:
    r = requests.get(f"{PL_API}/fixtures/{int(fid)}", headers=PL_HEADERS, timeout=30)
    r.raise_for_status()
    for o in r.json().get("matchOfficials") or []:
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


# ---------------------------------------------------------------- Bundesliga (DFB)

_DFB_WHEN = re.compile(r"(\d{2}\.\d{2}\.\d{4})\D{1,12}?(\d{1,2}:\d{2})")
_DFB_COMP = re.compile(r"^(?P<comp>[^()]*?(?:Bundesliga|Liga|Pokal)[^()]*?)\W*(?:\d+\W*Spieltag|Spieltag\W*\d+)?\W*$")
BERLIN = ZoneInfo("Europe/Berlin")


def parse_dfb(page: str) -> list[dict]:
    """Página de designaciones del DFB -> [{kickoff_utc, texts, referee}], solo de la Bundesliga masculina.

    Mezcla todas las competiciones, cada una bajo su título; se lee por el texto visible (fecha, equipos y
    "Nombre (SR)", el árbitro principal) para no depender de las clases del HTML. Sin título reconocido no
    se devuelve nada: la liga femenina comparte nombres de club.
    """
    page = re.sub(r"(?is)<(script|style|svg|head)\b.*?</\1>", " ", page)
    toks = [re.sub(r"\s+", " ", html.unescape(t)).strip() for t in re.split(r"<[^>]+>", page)]
    out, comp, cur, prev = [], None, None, ""
    for t in (t for t in toks if t):
        when, head = _DFB_WHEN.search(t), _DFB_COMP.match(t)
        if when:
            local = dt.datetime.strptime(" ".join(when.groups()), "%d.%m.%Y %H:%M").replace(tzinfo=BERLIN)
            cur = {"comp": comp, "kickoff_utc": local.astimezone(dt.timezone.utc).strftime(FMT), "texts": [],
                   "referee": None}
            out.append(cur)
        elif head and "(" not in t:
            comp, cur = head["comp"].strip(), None
        elif cur is not None and cur["referee"] is None:
            if "(SR)" in t:
                cur["referee"] = t.split("(SR)")[0].strip() or prev
            else:
                cur["texts"].append(t)
        prev = t
    return [{k: x[k] for k in ("kickoff_utc", "texts", "referee")} for x in out
            if x["comp"] == "Bundesliga" and x["referee"]]


def sync_dfb(con, now: dt.datetime) -> int:
    pending = con.execute("SELECT * FROM matches WHERE league='D1' AND referee IS NULL AND kickoff_utc > ? "
                          "AND kickoff_utc < ?", (now.strftime(FMT), (now + dt.timedelta(days=DAYS_AHEAD)).strftime(FMT))
                          ).fetchall()
    if not pending:
        return 0
    known = {r[0] for r in con.execute("SELECT DISTINCT home FROM matches WHERE league='D1'")}
    by_teams = {(p["home"], p["away"]): p for p in pending}
    r = requests.get(DFB_URL, headers=UA, timeout=30)
    r.raise_for_status()
    n = 0
    for d in parse_dfb(r.text):
        teams = list(dict.fromkeys(t for t in (names.match_known(x, None, known) for x in d["texts"]) if t))
        m = by_teams.get(tuple(teams[:2]))
        if m is None or m["kickoff_utc"][:10] != d["kickoff_utc"][:10]:
            continue
        n += con.execute("UPDATE matches SET referee=?, referee_source='dfb' WHERE match_key=? AND referee IS NULL",
                         (names.strip_title(d["referee"]), m["match_key"])).rowcount
    return n


def sync(con) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    out = {}
    for name, fn in (("SP1", sync_rfef), ("E0", sync_premier), ("D1", sync_dfb)):
        try:
            out[name] = fn(con, now)
        except Exception as e:  # noqa: BLE001
            log.warning("Árbitros %s: %s", name, e)
            out[name] = f"error: {str(e)[:150]}"
    return out
