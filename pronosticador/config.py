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
SITE_DATA_DIR = ROOT / "docs" / "data"
OVERRIDES_DIR = ROOT / "overrides"

MODEL_VERSION = "1.0"

# Ligas de la primera versión. Clave = código de división de football-data.co.uk
LEAGUES = {
    "SP1": {"name": "LaLiga", "fdorg": "PD", "flag": "🇪🇸", "tz": "Europe/Madrid"},
    "E0": {"name": "Premier League", "fdorg": "PL", "flag": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "tz": "Europe/London"},
}
EUROPE_COMPS = ["CL"]  # para detectar semana europea (calendario de football-data.org)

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
