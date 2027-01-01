"""Equivalencias de nombres de equipos y árbitros entre fuentes.

El nombre canónico de un equipo es el de football-data.co.uk.
Se pueden añadir correcciones manuales en overrides/team_names.csv (fdorg_name,canonical).
"""
from __future__ import annotations

import csv
import difflib
import logging
import re
import unicodedata

from . import config

log = logging.getLogger(__name__)

STOP = {"fc", "cf", "afc", "ud", "cd", "rcd", "sd", "rc", "ca", "sad", "club", "de", "del", "la",
        "futbol", "balompie", "and", "&", "hove", "albion", "the"}

# nombre normalizado de football-data.org -> nombre de football-data.co.uk
ALIASES = {
    # LaLiga
    "deportivo alaves": "Alaves", "alaves": "Alaves",
    "athletic": "Ath Bilbao", "athletic bilbao": "Ath Bilbao",
    "atletico madrid": "Ath Madrid", "atletico": "Ath Madrid", "atleti": "Ath Madrid",
    "barcelona": "Barcelona", "barca": "Barcelona",
    "real betis": "Betis", "betis": "Betis",
    "celta vigo": "Celta", "celta": "Celta",
    "espanyol barcelona": "Espanol", "espanyol": "Espanol",
    "getafe": "Getafe", "girona": "Girona", "levante": "Levante", "mallorca": "Mallorca",
    "osasuna": "Osasuna", "real oviedo": "Oviedo", "oviedo": "Oviedo",
    "real madrid": "Real Madrid", "sevilla": "Sevilla",
    "real sociedad": "Sociedad", "sociedad": "Sociedad",
    "valencia": "Valencia", "rayo vallecano madrid": "Vallecano", "rayo vallecano": "Vallecano",
    "villarreal": "Villarreal", "elche": "Elche", "las palmas": "Las Palmas",
    "leganes": "Leganes", "real valladolid": "Valladolid", "valladolid": "Valladolid",
    "cadiz": "Cadiz", "granada": "Granada", "almeria": "Almeria", "eibar": "Eibar",
    "racing santander": "Santander", "racing de santander": "Santander", "real racing club": "Santander", "real racing santander": "Santander", "racing": "Santander",
    "deportivo coruna": "La Coruna", "deportivo": "La Coruna",
    "sporting gijon": "Sp Gijon", "real sporting gijon": "Sp Gijon",
    "real zaragoza": "Zaragoza", "malaga": "Malaga", "huesca": "Huesca", "cordoba": "Cordoba",
    "tenerife": "Tenerife", "burgos": "Burgos", "castellon": "Castellon", "mirandes": "Mirandes",
    "albacete": "Albacete", "eldense": "Eldense", "andorra": "Andorra",
    # Europa (nombres de football-data.co.uk)
    "hamburger sv": "Hamburg", "hsv": "Hamburg", "olympique lyonnais": "Lyon", "olympique lyon": "Lyon",
    "paris saint germain": "Paris SG", "psg": "Paris SG", "stade rennais": "Rennes", "angers sco": "Angers",
    "angers": "Angers", "psv": "PSV Eindhoven", "psv eindhoven": "PSV Eindhoven", "az": "AZ Alkmaar",
    "az alkmaar": "AZ Alkmaar", "nec": "Nijmegen", "nec nijmegen": "Nijmegen",
    "sporting clube portugal": "Sp Lisbon", "sporting cp": "Sp Lisbon", "sporting lisbon": "Sp Lisbon",
    "gd estoril praia": "Estoril", "estoril praia": "Estoril", "vitoria sc": "Guimaraes", "vitoria guimaraes": "Guimaraes",
    "sporting clube braga": "Sp Braga", "braga": "Sp Braga", "sporting braga": "Sp Braga",
    "estrela amadora": "Estrela", "amadora": "Estrela", "bayern munchen": "Bayern Munich",
    "bayern munich": "Bayern Munich", "borussia dortmund": "Dortmund", "bayer 04 leverkusen": "Leverkusen",
    "bayer leverkusen": "Leverkusen", "rb leipzig": "RB Leipzig", "rasenballsport leipzig": "RB Leipzig", "arminia bielefeld": "Bielefeld", "eintracht frankfurt": "Ein Frankfurt",
    "borussia monchengladbach": "M'gladbach", "vfb stuttgart": "Stuttgart", "inter milano": "Inter",
    "internazionale": "Inter", "ac milan": "Milan", "milan": "Milan", "juventus": "Juventus", "ssc napoli": "Napoli",
    "napoli": "Napoli", "atalanta bc": "Atalanta", "atalanta": "Atalanta", "as roma": "Roma", "ss lazio": "Lazio",
    "olympique marseille": "Marseille", "olympique de marseille": "Marseille", "as monaco": "Monaco",
    "monaco": "Monaco", "losc lille": "Lille", "lille": "Lille", "rc lens": "Lens", "ogc nice": "Nice",
    "sl benfica": "Benfica", "benfica": "Benfica", "fc porto": "Porto", "porto": "Porto", "ajax": "Ajax",
    "afc ajax": "Ajax", "feyenoord": "Feyenoord", "feyenoord rotterdam": "Feyenoord", "fc twente": "Twente",
    "club brugge": "Club Brugge", "club brugge kv": "Club Brugge", "royale union saint gilloise": "St. Gilloise",
    "union saint gilloise": "St. Gilloise", "galatasaray": "Galatasaray", "fenerbahce": "Fenerbahce",
    "celtic": "Celtic", "rangers": "Rangers", "olympiakos": "Olympiakos", "olympiacos": "Olympiakos",
    "olympiacos piraeus": "Olympiakos", "paok": "PAOK", "pae aek": "AEK", "aek athens": "AEK", "aek": "AEK", "panathinaikos": "Panathinaikos",
    # Bundesliga (nombres de football-data.org, DFB, ESPN y Highlightly)
    "sc freiburg": "Freiburg", "freiburg": "Freiburg", "augsburg": "Augsburg", "stuttgart": "Stuttgart",
    "tsg hoffenheim": "Hoffenheim", "tsg hoffenheim 1899": "Hoffenheim", "hoffenheim": "Hoffenheim",
    "union berlin": "Union Berlin", "mainz": "Mainz", "fsv mainz": "Mainz", "mainz 05": "Mainz",
    "sv werder bremen": "Werder Bremen", "werder bremen": "Werder Bremen", "bremen": "Werder Bremen",
    "vfl wolfsburg": "Wolfsburg", "wolfsburg": "Wolfsburg", "koln": "FC Koln", "cologne": "FC Koln",
    "heidenheim": "Heidenheim", "st pauli": "St Pauli", "vfl bochum": "Bochum", "bochum": "Bochum",
    "schalke": "Schalke 04", "hamburg": "Hamburg", "hamburger": "Hamburg", "holstein kiel": "Holstein Kiel",
    "kieler sv holstein": "Holstein Kiel", "sv elversberg": "Elversberg", "elversberg": "Elversberg",
    "sc paderborn": "Paderborn", "paderborn": "Paderborn", "hertha bsc": "Hertha", "hertha berlin": "Hertha",
    "sv darmstadt": "Darmstadt", "hannover": "Hannover", "hannover sv": "Hannover",
    "borussia m gladbach": "M'gladbach", "monchengladbach": "M'gladbach", "gladbach": "M'gladbach",
    "bayern": "Bayern Munich", "leverkusen": "Leverkusen", "leipzig": "RB Leipzig", "dortmund": "Dortmund",
    "frankfurt": "Ein Frankfurt",
    # Serie A (nombres de football-data.org, ESPN y Highlightly)
    "internazionale milano": "Inter", "inter": "Inter", "inter milan": "Inter", "roma": "Roma", "lazio": "Lazio",
    "fiorentina": "Fiorentina", "acf fiorentina": "Fiorentina", "bologna": "Bologna", "torino": "Torino",
    "udinese": "Udinese", "udinese calcio": "Udinese", "genoa": "Genoa", "genoa cfc": "Genoa",
    "cagliari": "Cagliari", "cagliari calcio": "Cagliari", "parma": "Parma", "parma calcio": "Parma",
    "lecce": "Lecce", "us lecce": "Lecce", "sassuolo": "Sassuolo", "us sassuolo calcio": "Sassuolo",
    "como": "Como", "monza": "Monza", "ac monza": "Monza", "venezia": "Venezia", "frosinone": "Frosinone",
    "frosinone calcio": "Frosinone", "hellas verona": "Verona", "verona": "Verona", "empoli": "Empoli",
    "salernitana": "Salernitana", "us salernitana": "Salernitana", "spezia": "Spezia", "spezia calcio": "Spezia",
    "sampdoria": "Sampdoria", "uc sampdoria": "Sampdoria", "cremonese": "Cremonese", "us cremonese": "Cremonese",
    "pisa": "Pisa", "ac pisa": "Pisa", "palermo": "Palermo", "benevento": "Benevento", "crotone": "Crotone",
    # Ligue 1 y Portugal (nombres de football-data.org, ESPN y Highlightly)
    "paris": "Paris FC", "racing lens": "Lens", "lens": "Lens", "stade brestois": "Brest", "brest": "Brest",
    "strasbourg alsace": "Strasbourg", "strasbourg": "Strasbourg", "le havre ac": "Le Havre", "le havre": "Le Havre",
    "le mans": "Le Mans", "es troyes ac": "Troyes", "troyes": "Troyes", "lorient": "Lorient", "toulouse": "Toulouse",
    "aj auxerre": "Auxerre", "auxerre": "Auxerre", "nice": "Nice", "rennes": "Rennes", "nantes": "Nantes",
    "saint etienne": "St Etienne", "as saint etienne": "St Etienne", "lyon": "Lyon", "marseille": "Marseille",
    "sport lisboa e benfica": "Benfica", "nacional": "Nacional", "c d nacional": "Nacional",
    "maritimo": "Maritimo", "cs maritimo": "Maritimo", "casa pia ac": "Casa Pia", "casa pia": "Casa Pia",
    "academico viseu": "Academico Viseu", "academico": "Academico Viseu", "famalicao": "Famalicao",
    "estrela da amadora": "Estrela", "estrela": "Estrela", "estoril": "Estoril", "alverca": "Alverca",
    "vitoria": "Guimaraes", "sporting": "Sp Lisbon", "sporting clube de portugal": "Sp Lisbon",
    "sporting clube de braga": "Sp Braga",
    # Premier
    "atletico madrid": "Ath Madrid", "real betis": "Betis", "athletic club": "Ath Bilbao", "atletico madrid": "Ath Madrid", "celta vigo": "Celta",
    "sd huesca": "Huesca", "deportivo alaves": "Alaves", "real valladolid": "Valladolid",
    "west bromwich albion": "West Brom", "brighton hove": "Brighton", "manchester utd": "Man United",
    "arsenal": "Arsenal", "aston villa": "Aston Villa", "bournemouth": "Bournemouth",
    "brentford": "Brentford", "brighton": "Brighton", "burnley": "Burnley", "chelsea": "Chelsea",
    "crystal palace": "Crystal Palace", "everton": "Everton", "fulham": "Fulham",
    "leeds united": "Leeds", "leeds": "Leeds", "liverpool": "Liverpool",
    "manchester city": "Man City", "man city": "Man City",
    "manchester united": "Man United", "man united": "Man United", "man utd": "Man United",
    "spurs": "Tottenham", "nott m forest": "Nott'm Forest", "nottm forest": "Nott'm Forest",
    "newcastle united": "Newcastle", "newcastle": "Newcastle",
    "nottingham forest": "Nott'm Forest", "nottingham": "Nott'm Forest",
    "sunderland": "Sunderland", "tottenham hotspur": "Tottenham", "tottenham": "Tottenham",
    "west ham united": "West Ham", "west ham": "West Ham",
    "wolverhampton wanderers": "Wolves", "wolverhampton": "Wolves", "wolves": "Wolves",
    "ipswich town": "Ipswich", "leicester city": "Leicester", "southampton": "Southampton",
    "luton town": "Luton", "sheffield united": "Sheffield United", "coventry city": "Coventry",
    "middlesbrough": "Middlesbrough", "hull city": "Hull", "stoke city": "Stoke",
    "norwich city": "Norwich", "watford": "Watford", "west bromwich": "West Brom",
    "swansea city": "Swansea", "birmingham city": "Birmingham", "millwall": "Millwall",
    "bristol city": "Bristol City", "queens park rangers": "QPR", "cardiff city": "Cardiff",
    "preston north end": "Preston", "blackburn rovers": "Blackburn", "derby county": "Derby",
    "wrexham": "Wrexham", "portsmouth": "Portsmouth", "charlton athletic": "Charlton",
}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm(s: str) -> str:
    s = strip_accents(s).lower()
    s = re.sub(r"[^a-z0-9& ]", " ", s)
    toks = [t for t in s.split() if t not in STOP and not re.fullmatch(r"\d+", t)]
    return " ".join(toks)


def _load_overrides() -> dict[str, str]:
    p = config.OVERRIDES_DIR / "team_names.csv"
    out = {}
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("fdorg_name") and row.get("canonical"):
                    out[norm(row["fdorg_name"])] = row["canonical"].strip()
    return out


_OVR = None
UNMAPPED: set[str] = set()


def canonical_team(name: str, short: str | None = None, known: set[str] | None = None, quiet: bool = False) -> str:
    """Convierte un nombre de football-data.org al canónico de football-data.co.uk.

    quiet: no avisar si no hay equivalencia (listas que mezclan equipos de otros países)."""
    global _OVR
    if _OVR is None:
        _OVR = _load_overrides()
    for cand in (name, short):
        if not cand:
            continue
        n = norm(cand)
        if n in _OVR:
            return _OVR[n]
        if n in ALIASES:
            return ALIASES[n]
    if known:
        if name in known:
            return name
        kn = {norm(k): k for k in known}
        for cand in (name, short):
            if not cand:
                continue
            m = difflib.get_close_matches(norm(cand), list(kn), n=1, cutoff=0.8)
            if m:
                return kn[m[0]]
    if quiet:
        return short or name
    UNMAPPED.add(name)
    log.warning("Equipo sin equivalencia: %s (%s)", name, short)
    return short or name


def match_known(name: str | None, short: str | None, known: set[str]) -> str | None:
    """Como canonical_team, pero solo devuelve equipos conocidos y sin avisar (rivales de otras categorías)."""
    global _OVR
    if _OVR is None:
        _OVR = _load_overrides()
    kn = {norm(k): k for k in known}
    for cand in (name, short):
        if not cand:
            continue
        n = norm(cand)
        for table in (_OVR, ALIASES):
            if n in table and table[n] in known:
                return table[n]
        if cand in known:
            return cand
        if n in kn:
            return kn[n]
    for cand in (name, short):
        if cand:
            m = difflib.get_close_matches(norm(cand), list(kn), n=1, cutoff=0.88)
            if m:
                return kn[m[0]]
    return None


def strip_title(name: str) -> str:
    """'Dr. Robin Braun' -> 'Robin Braun' (la federación alemana pone el título y otras fuentes no)."""
    return re.sub(r"^(?:(?:Prof|Dr)\b\.?\s*)+", "", name.strip())


def referee_key(name: str | None, league: str) -> str | None:
    """Clave normalizada de árbitro.

    Premier (football-data.co.uk usa 'M Oliver'): inicial + último apellido.
    Resto: nombre completo sin acentos.
    """
    if not name or str(name).strip().lower() in {"nan", "none", ""}:
        return None
    s = strip_accents(strip_title(str(name))).strip()
    s = re.sub(r"\s+", " ", s)
    parts = s.replace(".", " ").split()
    if league == "E0":
        if len(parts) == 1:
            return parts[0].title()
        return f"{parts[0][0].upper()} {parts[-1].title()}"
    return " ".join(p.title() for p in parts)


def unify_referee_keys(keys) -> dict[str, str]:
    """Une variantes del mismo árbitro (LaLiga): 'Ricardo De Burgos' -> 'Ricardo De Burgos Bengoechea'.

    Dos claves son la misma persona si empiezan por el mismo nombre de pila y todos los apellidos de la
    más corta están en la más larga. Si una clave corta encaja con varias largas distintas (ambigua),
    se deja como está. Se elige como canónica la variante más completa.
    """
    uniq = sorted({k for k in keys if isinstance(k, str) and k.strip()}, key=lambda k: (-len(k.split()), k))
    toks = {k: k.lower().split() for k in uniq}
    out: dict[str, str] = {}
    for k in uniq:
        t = toks[k]
        if len(t) < 2:
            continue
        cands = [c for c in uniq if c != k and len(toks[c]) > len(t) and toks[c][0] == t[0]
                 and all(x in toks[c][1:] for x in t[1:])]
        roots = {out.get(c, c) for c in cands}
        if len(roots) == 1:
            out[k] = roots.pop()
    return out
