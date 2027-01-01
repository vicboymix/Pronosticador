"""Configuración general del pronosticador."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"          # datos de terceros: NO se publican (.gitignore)
DB_PATH = DATA_DIR / "pronosticador.sqlite"
DB_DUMP_PATH = DATA_DIR / "pronosticador.sql"
PARAMS_PATH = DATA_DIR / "params.json"
CALIBRATION_PATH = DATA_DIR / "calibration.json"
CARDS_STAGE_PATH = DATA_DIR / "cards_stage.json"
SITE_DATA_DIR = ROOT / "docs" / "data"
OVERRIDES_DIR = ROOT / "overrides"

# Versión del modelo: se sube SOLO cuando cambia cómo se calcula un pronóstico, y cada cambio se anota en
# data/changelog.json con su motivo y su efecto en el backtest.
MODEL_VERSION = "1.6"
CHANGELOG_PATH = DATA_DIR / "changelog.json"
BACKTEST_HISTORY_PATH = DATA_DIR / "backtest_history.json"

# Ligas con pronóstico propio. Clave = código de división de football-data.co.uk
# past_referees: temporadas anteriores cuyo árbitro se lee de football-data.org (el CSV no lo trae)
# beta: la web pone "beta" junto al nombre hasta ver cómo va en directo
# referee: False si el árbitro no entra en las tarjetas (en la Bundesliga no mejora el pronóstico y la federación
# alemana no permite leer sus designaciones con programas; en la Ligue 1 tampoco mejora, y en Portugal aún hay
# pocos datos para saberlo)
LEAGUES = {
    "SP1": {"name": "LaLiga", "fdorg": "PD", "flag": "🇪🇸", "tz": "Europe/Madrid"},
    "E0": {"name": "Premier League", "fdorg": "PL", "flag": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "tz": "Europe/London"},
    "D1": {"name": "Bundesliga", "fdorg": "BL1", "flag": "🇩🇪", "tz": "Europe/Berlin",
           "referee": False},
    "I1": {"name": "Serie A", "fdorg": "SA", "flag": "🇮🇹", "tz": "Europe/Rome", "past_referees": 3,
           "beta": True},
    "F1": {"name": "Ligue 1", "fdorg": "FL1", "flag": "🇫🇷", "tz": "Europe/Paris", "referee": False, "beta": True},
    "P1": {"name": "Liga Portugal", "fdorg": "PPL", "flag": "🇵🇹", "tz": "Europe/Lisbon", "referee": False, "beta": True},
}
EUROPE_COMPS = ["CL"]

# Champions: se pronostica con la fuerza de cada equipo en su liga + el nivel de su liga
CUPS = {"CL": {"name": "Champions League", "fdorg": "CL", "flag": "🏆"}}
# Ligas de origen de los equipos europeos (football-data.co.uk) -> código football-data.org (si lo hay)
DOMESTIC = {
    "E0": "PL", "SP1": "PD", "D1": "BL1", "I1": "SA", "F1": "FL1", "N1": "DED", "P1": "PPL",
    "B1": None, "T1": None, "SC0": None, "G1": None,
}
# Nivel previo de cada liga (escala logarítmica de goles, Inglaterra = 0). Se reajusta con los
# partidos europeos de la temporada; esto solo es el punto de partida.
LEAGUE_STRENGTH_PRIOR = {
    "E0": 0.0, "SP1": -0.08, "D1": -0.12, "I1": -0.12, "F1": -0.22, "P1": -0.30, "N1": -0.32,
    "B1": -0.42, "T1": -0.45, "SC0": -0.55, "G1": -0.55, "OTHER": -0.60,
}  # para detectar semana europea (calendario de football-data.org)

# Temporadas de histórico que se descargan (además de la actual)
HISTORY_SEASONS = 6
# Días hacia delante para publicar pronósticos
HORIZON_DAYS = 10

FDORG_TOKEN = os.environ.get("FOOTBALL_DATA_ORG_TOKEN", "").strip()

# Derbis / rivalidades (nombres de football-data.co.uk)
DERBIES = {
    frozenset(p) for p in [
        ("Real Madrid", "Ath Madrid"), ("Real Madrid", "Barcelona"), ("Barcelona", "Espanol"),
        ("Sevilla", "Betis"), ("Ath Bilbao", "Sociedad"), ("Valencia", "Levante"),
        ("Real Madrid", "Getafe"), ("Ath Madrid", "Getafe"), ("Real Madrid", "Vallecano"),
        ("Ath Madrid", "Vallecano"), ("Celta", "La Coruna"), ("Oviedo", "Sp Gijon"),
        ("Valencia", "Villarreal"), ("Osasuna", "Alaves"), ("Real Madrid", "Leganes"),
        ("Arsenal", "Tottenham"), ("Liverpool", "Everton"), ("Man United", "Man City"),
        ("Man United", "Liverpool"), ("Chelsea", "Arsenal"), ("Chelsea", "Tottenham"),
        ("Newcastle", "Sunderland"), ("Aston Villa", "Wolves"), ("Crystal Palace", "Brighton"),
        ("West Ham", "Tottenham"), ("West Ham", "Chelsea"), ("Arsenal", "Man United"),
        ("Leeds", "Man United"), ("Fulham", "Chelsea"), ("Nott'm Forest", "Leicester"),
        ("Dortmund", "Schalke 04"), ("Bayern Munich", "Dortmund"), ("FC Koln", "M'gladbach"),
        ("FC Koln", "Leverkusen"), ("Hamburg", "Werder Bremen"), ("Hamburg", "St Pauli"),
        ("Union Berlin", "Hertha"), ("Bayern Munich", "Augsburg"), ("Dortmund", "M'gladbach"),
        ("Ein Frankfurt", "Mainz"), ("Stuttgart", "Hoffenheim"), ("Dortmund", "Bochum"), ("Schalke 04", "Bochum"),
        ("Inter", "Milan"), ("Roma", "Lazio"), ("Juventus", "Torino"), ("Juventus", "Inter"),
        ("Genoa", "Sampdoria"), ("Napoli", "Roma"), ("Juventus", "Napoli"), ("Fiorentina", "Juventus"),
        ("Atalanta", "Brescia"), ("Bologna", "Fiorentina"), ("Napoli", "Salernitana"), ("Venezia", "Verona"),
        ("Paris SG", "Marseille"), ("Paris SG", "Paris FC"), ("Lyon", "St Etienne"), ("Lyon", "Marseille"),
        ("Lille", "Lens"), ("Nice", "Monaco"), ("Nice", "Marseille"), ("Rennes", "Nantes"), ("Rennes", "Lorient"),
        ("Rennes", "Brest"), ("Brest", "Lorient"), ("Benfica", "Sp Lisbon"), ("Benfica", "Porto"),
        ("Porto", "Sp Lisbon"), ("Sp Braga", "Guimaraes"), ("Porto", "Boavista"), ("Maritimo", "Nacional"),
    ]
}


def season_start_year(d: dt.date) -> int:
    """La temporada empieza en julio."""
    return d.year if d.month >= 7 else d.year - 1


def season_code(start_year: int) -> str:
    """2025 -> '2526' (formato de football-data.co.uk)."""
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def season_label(start_year: int) -> str:
    return f"{start_year}-{(start_year + 1) % 100:02d}"


# Cuotas y apuestas de valor: desactivado por decisión de Victor (primero pulir los pronósticos).
# Además, las condiciones de Highlightly prohíben usar sus datos para apuestas: no reactivar
# mientras Highlightly alimente el modelo. El código se conserva en odds.py y value.py.
VALUE_ENABLED = False
