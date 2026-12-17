"""Detección de apuestas de valor: compara nuestra probabilidad con las cuotas.

valor = probabilidad del modelo x mejor cuota - 1   (positivo = la cuota paga más de lo que debería)
sobre_media = mejor cuota / cuota media del mercado - 1   (cuánto se paga por encima de lo habitual)
"""
from __future__ import annotations

MIN_EDGE = 0.05      # 5 % de valor mínimo para marcarla
MIN_PROB = 0.12      # no marcar resultados muy improbables
MAX_PRICE = 8.0

LABELS = {
    ("1x2", "home"): "Victoria local", ("1x2", "draw"): "Empate", ("1x2", "away"): "Victoria visitante",
    ("totals", "over"): "Más de {line} goles", ("totals", "under"): "Menos de {line} goles",
    ("btts", "yes"): "Ambos marcan: sí", ("btts", "no"): "Ambos marcan: no",
}


def model_prob(pay: dict, market: str, selection: str, line: float | None = None) -> float | None:
    g = pay.get("goals") or {}
    if market == "1x2":
        return g.get({"home": "p_home", "draw": "p_draw", "away": "p_away"}[selection])
    if market == "totals" and line is not None:
        p = g.get(f"over_{line}")
        if p is None:
            return None
        return p if selection == "over" else 1 - p
    if market == "btts":
        p = g.get("btts")
        return None if p is None else (p if selection == "yes" else 1 - p)
    return None


def market_probs(offers: list[dict]) -> dict:
    """Probabilidad implícita sin margen a partir de la cuota media, por mercado."""
    groups: dict = {}
    for o in offers:
        if o.get("avg"):
            groups.setdefault((o["market"], o.get("line")), []).append(o)
    out = {}
    for k, os_ in groups.items():
        need = 3 if k[0] == "1x2" else 2
        if len(os_) != need:
            continue
        # Pinnacle (la casa de referencia) si está en todas las selecciones; si no, la media
        ref = [o.get("pinnacle") for o in os_]
        prices = ref if all(ref) else [o["avg"] for o in os_]
        inv = [1 / x for x in prices]
        s = sum(inv)
        for o, v in zip(os_, inv):
            out[(o["market"], o["selection"], o.get("line"))] = v / s
    return out


def evaluate(pay: dict, offers: list[dict], blend: float = 1.0) -> list[dict]:
    """offers: [{market, selection, line, best, best_book, avg}] -> mercados con su valor.

    blend: peso del modelo frente al mercado (1 = solo modelo). Mezclar con el mercado reduce
    falsos avisos de valor que en realidad son errores del modelo."""
    out = []
    mk = market_probs(offers) if blend < 1 else {}
    for o in offers:
        p = model_prob(pay, o["market"], o["selection"], o.get("line"))
        pm = mk.get((o["market"], o["selection"], o.get("line")))
        p_model = p
        if p is not None and pm is not None:
            p = blend * p + (1 - blend) * pm
        if p is None or not o.get("best"):
            continue
        edge = p * o["best"] - 1
        vs_avg = (o["best"] / o["avg"] - 1) if o.get("avg") else None
        label = LABELS.get((o["market"], o["selection"]), o["selection"]).format(line=str(o.get("line")).replace(".", ","))
        out.append({**o, "label": label, "p": p, "p_model": p_model, "p_market": pm,
                    "fair": 1 / p if p > 0 else None, "edge": edge, "vs_avg": vs_avg,
                    "value": bool(edge >= MIN_EDGE and p >= MIN_PROB and o["best"] <= MAX_PRICE)})
    return out


def offers_from_row(r: dict) -> list[dict]:
    """Ofertas a partir de las columnas de football-data.co.uk (mejor cuota y media)."""
    offers = []
    for sel, mk, av, cl in (("home", "m_h", "o_h", "mc_h"), ("draw", "m_d", "o_d", "mc_d"), ("away", "m_a", "o_a", "mc_a")):
        if r.get(mk):
            offers.append({"market": "1x2", "selection": sel, "line": None, "best": r[mk], "best_book": "mejor del mercado",
                           "avg": r.get(av), "closing": r.get(cl)})
    for sel, mk, av, cl in (("over", "m_o25", "a_o25", "mc_o25"), ("under", "m_u25", "a_u25", "mc_u25")):
        if r.get(mk):
            offers.append({"market": "totals", "selection": sel, "line": 2.5, "best": r[mk],
                           "best_book": "mejor del mercado", "avg": r.get(av), "closing": r.get(cl)})
    return offers


def won(market: str, selection: str, line, res: dict) -> bool | None:
    hg, ag = res.get("hg"), res.get("ag")
    if hg is None or ag is None:
        return None
    if market == "1x2":
        return {"home": hg > ag, "draw": hg == ag, "away": hg < ag}[selection]
    if market == "totals":
        return (hg + ag > line) if selection == "over" else (hg + ag < line)
    if market == "btts":
        both = hg > 0 and ag > 0
        return both if selection == "yes" else not both
    return None


def settle(bets: list[dict]) -> dict:
    """Resumen: número de apuestas, acierto, rentabilidad (stake 1) y valor frente al cierre."""
    if not bets:
        return {"n": 0}
    n = len(bets)
    profit = sum((b["best"] - 1) if b["won"] else -1 for b in bets)
    clv = [b["best"] / b["closing"] - 1 for b in bets if b.get("closing")]
    return {"n": n, "hits": sum(b["won"] for b in bets), "hit_rate": sum(b["won"] for b in bets) / n,
            "profit": profit, "roi": profit / n, "avg_price": sum(b["best"] for b in bets) / n,
            "clv": sum(clv) / len(clv) if clv else None, "clv_positive": (sum(c > 0 for c in clv) / len(clv)) if clv else None}


def fit_blend(records: list[tuple[dict, dict]]) -> dict:
    """Peso del modelo frente al mercado que minimiza el log-loss (1X2 y más/menos 2,5)."""
    import math
    best = {}
    for market in ("1x2", "totals"):
        rows = []
        for pay, res in records:
            offers = [o for o in offers_from_row(res) if o["market"] == market]
            mk = market_probs(offers)
            for o in offers:
                key = (o["market"], o["selection"], o.get("line"))
                pm = mk.get(key)
                p = model_prob(pay, *key)
                w = won(*key, res)
                if pm is None or p is None or w is None or not w:
                    continue
                rows.append((p, pm))
        if len(rows) < 200:
            best[market] = 1.0
            continue
        scores = {}
        for w10 in range(0, 11):
            w = w10 / 10
            scores[w] = -sum(math.log(max(w * p + (1 - w) * pm, 1e-9)) for p, pm in rows) / len(rows)
        best[market] = min(scores, key=scores.get)
        best[market + "_logloss"] = {str(k): round(v, 4) for k, v in scores.items()}
    return best
