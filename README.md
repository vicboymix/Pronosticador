# Pronosticador

Pronósticos de fútbol para **LaLiga**, **Premier League**, **Bundesliga**, **Serie A**, **Ligue 1** y **Liga Portugal**: 1X2, marcadores, más/menos goles, ambos marcan,
córners, tarjetas (con árbitro) y probabilidad de expulsión. Todo gratis: GitHub Actions calcula y GitHub Pages
publica la web (carpeta `docs/`).

## Cómo funciona

| Pieza | Qué hace |
|---|---|
| `pronosticador/fdcouk.py` | Descarga el histórico de [football-data.co.uk](https://www.football-data.co.uk/) (goles, tiros, córners, tarjetas, árbitro en Premier, cuotas de cierre). Se guarda en `data/raw/` y **no se publica**. |
| `pronosticador/fdorg.py` | Calendario, resultados y árbitro designado de [football-data.org](https://www.football-data.org/) (plan gratis), más Champions para detectar semana europea. Reintenta durante alrededor de un minuto si falla. Sin clave o caído usa `fixtures.csv` de football-data.co.uk, que solo añade partidos o árbitros que falten; la web avisa si el fallo se repite en dos pasadas seguidas. |
| `pronosticador/models.py` | Dixon-Coles con ponderación temporal, ventaja de campo y tiros a puerta; modelos log-lineales con binomial negativa para córners y tarjetas (con efecto árbitro encogido). |
| `pronosticador/cards_stage.py` | Ajuste de las tarjetas al partido (igualdad, derbi y fase de la temporada); el backtest recalcula sus pesos en `data/cards_stage.json`. |
| `pronosticador/forecast.py` | Pronóstico de un partido, nivel de confianza y calibración. |
| `pronosticador/evaluation.py` | Métricas (log-loss, RPS, Brier, acierto), comparación con la cuota de cierre, backtest semana a semana y recalibración que solo se aplica si mejora fuera de muestra. |
| `pronosticador/db.py` | SQLite con pronósticos **inmutables** (triggers que impiden modificarlos, borrarlos o guardarlos después del inicio). Se versiona como volcado de texto `data/pronosticador.sql`; los de partidos jugados hace más de 7 días pasan solos a archivos comprimidos en `data/archivo/`, que se vuelven a cargar en cada ejecución. |
| `docs/` | Web estática para móvil. |

## Automatización

- `Pronósticos` (cada 3 h): actualiza datos, evalúa partidos jugados, reajusta modelos y guarda pronósticos nuevos.
- `Pasadas previas`: un job espera y lanza `Pronósticos` cada 3 h y, además, 40 y 15 min antes de cada partido, para que el último pronóstico guardado tenga árbitro y datos al día. Al acabar su ventana (~5,7 h) se relanza solo, así que no depende de que GitHub cumpla la programación (que a menudo se salta); la programación cada 3 h queda de respaldo.
- Avisos en la web: si falta un árbitro que ya debería estar (LaLiga a menos de 24 h; Premier a menos de 30 min, por si solo lo da premierleague.com, ~1 h antes), si falla una fuente (la de árbitros, solo si falla dos pasadas seguidas), si un partido jugado hace más de 7 días sigue sin estadísticas de football-data.co.uk (en un parón no avisa), si un archivo de datos pasa de 50 MB (GitHub no admite más de 100) o si los datos llevan muchas horas sin actualizarse.
- `Backtest y recalibración` (lunes): backtest de las últimas temporadas y recalibración. Lanzándolo a mano con
  `tune` reajusta también los hiperparámetros.

## Ajustes manuales (solo respaldo)

- `overrides/referees.csv`: `home,away,referee` con los nombres de football-data.co.uk si un árbitro no llega solo (LaLiga se lee del PDF de designaciones de la RFEF; la Premier, de Highlightly alrededor de un día antes, con premierleague.com de respaldo; la Serie A, de Highlightly uno o dos días antes; en la Bundesliga, la Ligue 1 y la Liga Portugal no se usa el árbitro).
- `overrides/team_names.csv`: equivalencias de nombres si aparece un equipo nuevo sin mapear.

## Uso local

```bash
pip install -r requirements.txt
export FOOTBALL_DATA_ORG_TOKEN=...   # opcional
python -m pronosticador backtest     # primera vez
python -m pronosticador all
```

Uso personal y no comercial. Son probabilidades estimadas, no consejos de apuesta.
