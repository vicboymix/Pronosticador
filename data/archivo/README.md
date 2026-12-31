# Pronósticos antiguos

Pronósticos de partidos ya jugados, comprimidos (`.jsonl.xz`: una línea por pronóstico; la primera, los nombres de las
columnas). Los escribe y los lee `pronosticador/db.py`; la lista con su huella SHA-256 está en la tabla `archives` de
`data/pronosticador.sql`.

**No borrar ni cambiar ninguno:** no están en ningún otro sitio y no se pueden volver a generar. Si falta uno, la
actualización se para sin guardar nada.
