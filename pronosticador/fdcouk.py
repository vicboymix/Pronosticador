"""Descarga y normalización de los CSV de football-data.co.uk.

Los ficheros en bruto se guardan en data/raw (no se publican; ver .gitignore).
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from . import config

log = logging.getLogger(__name__)

BASE = "https://www.football-data.co.uk/mmz4281/{code}/{div}.csv"
FIXTURES_URL = "https://www.football-data.co.uk/fixtures.csv"
UA = {"User-Agent": "pronosticador-personal/1.0"}

REQUIRED = ["Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"]
OPTIONAL_NUM = {
    "HS": "hs", "AS": "as_", "HST": "hst", "AST": "ast", "HC": "hc", "AC": "ac",
    "HF": "hf", "AF": "af", "HY": "hy", "AY": "ay", "HR": "hr", "AR": "ar",
    "HTHG": "hthg", "HTAG": "htag",
}


def _download(url: str, dest: Path, max_age_h: float | None) -> Path | None:
    if os.environ.get("PRONOSTICADOR_OFFLINE"):
        return dest if dest.exists() else None
    if dest.exists() and max_age_h is None:
        return dest
    if dest.exists() and max_age_h is not None:
        age_h = (time.time() - dest.stat().st_mtime) / 3600
        if age_h < max_age_h:
            return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            if r.status_code == 404:
                log.info("No existe %s", url)
                return dest if dest.exists() else None
            r.raise_for_status()
            if b"HomeTeam" not in r.content[:2000]:
                raise ValueError("Respuesta sin cabecera esperada")
            dest.write_bytes(r.content)
            return dest
        except Exception as e:  # noqa: BLE001
            log.warning("Fallo descargando %s (%s), intento %d", url, e, attempt + 1)
            time.sleep(3 * (attempt + 1))
    return dest if dest.exists() else None


def download_league(div: str, today: dt.date | None = None) -> list[Path]:
    today = today or dt.date.today()
    cur = config.season_start_year(today)
    paths = []
    for y in range(cur - config.HISTORY_SEASONS, cur + 1):
        code = config.season_code(y)
        dest = config.RAW_DIR / code / f"{div}.csv"
        # Temporada actual: refrescar cada 12 h; pasadas: una vez (salvo la anterior, 1 semana)
        max_age = 12 if y == cur else (24 * 7 if y == cur - 1 else None)
        p = _download(BASE.format(code=code, div=div), dest, max_age)
        if p:
            paths.append(p)
    return paths


def _parse_date(s: pd.Series) -> pd.Series:
    d = pd.to_datetime(s, format="%d/%m/%Y", errors="coerce")
    d2 = pd.to_datetime(s, format="%d/%m/%y", errors="coerce")
    return d.fillna(d2)


def parse_csv(path: Path, div: str, season_year: int | None = None, fixtures: bool = False) -> pd.DataFrame:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    df = pd.read_csv(io.StringIO(text), on_bad_lines="skip")
    df.columns = [c.strip() for c in df.columns]
    for c in ("FTHG", "FTAG"):
        if fixtures and c not in df.columns:
            df[c] = np.nan
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"{path}: faltan columnas {missing}")
    df = df.dropna(subset=["HomeTeam", "AwayTeam"])
    out = pd.DataFrame({
        "league": df["Div"].astype(str).str.strip() if (not div and "Div" in df.columns) else div,
        "date": _parse_date(df["Date"]).dt.date,
        "time": df["Time"].astype(str) if "Time" in df.columns else "",
        "home": df["HomeTeam"].astype(str).str.strip(),
        "away": df["AwayTeam"].astype(str).str.strip(),
        "hg": pd.to_numeric(df["FTHG"], errors="coerce"),
        "ag": pd.to_numeric(df["FTAG"], errors="coerce"),
    })
    for src, dst in OPTIONAL_NUM.items():
        out[dst] = pd.to_numeric(df[src], errors="coerce") if src in df.columns else np.nan
    out["referee"] = df["Referee"].astype(str).str.strip() if "Referee" in df.columns else None
    out.loc[out["referee"].isin(["nan", "", "None"]), "referee"] = None

    def first(*cols):
        for c in cols:
            if c in df.columns:
                v = pd.to_numeric(df[c], errors="coerce")
                if v.notna().any():
                    return v
        return pd.Series(np.nan, index=df.index)

    # Cuotas de cierre (media del mercado; si no, Pinnacle; si no, Bet365)
    out["c_h"] = first("AvgCH", "PSCH", "B365CH").values
    out["c_d"] = first("AvgCD", "PSCD", "B365CD").values
    out["c_a"] = first("AvgCA", "PSCA", "B365CA").values
    out["c_o25"] = first("AvgC>2.5", "PC>2.5", "B365C>2.5").values
    out["c_u25"] = first("AvgC<2.5", "PC<2.5", "B365C<2.5").values
    # Mejor cuota del mercado y media antes del partido (momento de recogida de football-data.co.uk)
    out["m_h"] = first("MaxH", "BbMxH").values
    out["m_d"] = first("MaxD", "BbMxD").values
    out["m_a"] = first("MaxA", "BbMxA").values
    out["m_o25"] = first("Max>2.5", "BbMx>2.5").values
    out["m_u25"] = first("Max<2.5", "BbMx<2.5").values
    out["a_o25"] = first("Avg>2.5", "BbAv>2.5").values
    out["a_u25"] = first("Avg<2.5", "BbAv<2.5").values
    out["mc_h"] = first("MaxCH").values
    out["mc_d"] = first("MaxCD").values
    out["mc_a"] = first("MaxCA").values
    out["mc_o25"] = first("MaxC>2.5").values
    out["mc_u25"] = first("MaxC<2.5").values
    # Cuotas de apertura (para fixtures futuros)
    out["o_h"] = first("AvgH", "PSH", "B365H").values
    out["o_d"] = first("AvgD", "PSD", "B365D").values
    out["o_a"] = first("AvgA", "PSA", "B365A").values
    out = out.dropna(subset=["date"])
    if season_year is None:
        season_year = config.season_start_year(out["date"].min())
    out["season"] = season_year
    return out.reset_index(drop=True)


def load_history(div: str, today: dt.date | None = None, download: bool = True) -> pd.DataFrame:
    today = today or dt.date.today()
    paths = download_league(div, today) if download else sorted(config.RAW_DIR.glob(f"*/{div}.csv"))
    frames = []
    for p in paths:
        code = p.parent.name
        try:
            y = 2000 + int(code[:2])
            frames.append(parse_csv(p, div, y))
        except Exception as e:  # noqa: BLE001
            log.error("No se pudo leer %s: %s", p, e)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df = df.dropna(subset=["hg", "ag"])
    df = df.sort_values("date").reset_index(drop=True)
    return df


def load_fixtures(today: dt.date | None = None) -> pd.DataFrame:
    """Próximos partidos de football-data.co.uk (respaldo si no hay football-data.org)."""
    p = _download(FIXTURES_URL, config.RAW_DIR / "fixtures.csv", max_age_h=3)
    if not p:
        return pd.DataFrame()
    try:
        df = parse_csv(p, "", season_year=config.season_start_year(today or dt.date.today()), fixtures=True)
    except Exception as e:  # noqa: BLE001
        log.error("fixtures.csv ilegible: %s", e)
        return pd.DataFrame()
    log.info("fixtures.csv: %d filas; ligas %s; fechas %s a %s", len(df),
             df["league"].value_counts().to_dict(), df["date"].min(), df["date"].max())
    return df[df["league"].isin(config.LEAGUES)].reset_index(drop=True)
