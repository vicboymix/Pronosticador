"""Uso: python -m pronosticador [all|update|predict|evaluate|backtest|tune|site|rivales|mejoras|alineaciones|liga|fuentes|frescura|xg|candidatas]"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import db, pipeline


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pronosticador")
    ap.add_argument("task", nargs="?", default="all",
                    choices=["all", "update", "predict", "evaluate", "backtest", "tune", "site", "rivales", "mejoras", "alineaciones", "liga", "fuentes", "frescura", "xg", "candidatas"])
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("pronosticador")
    db.restore()
    status = None
    if args.task in ("all", "update"):
        status = pipeline.update()
        log.info("update: %s", json.dumps(status, ensure_ascii=False))
    if args.task in ("all", "evaluate"):
        log.info("evaluate: %s", pipeline.evaluate())
    if args.task == "rivales":
        from . import rival_study
        rival_study.run()
        return 0
    if args.task == "alineaciones":
        from . import lineup_study
        lineup_study.run()
        return 0
    if args.task == "liga":
        from . import league_study
        league_study.run()
        return 0
    if args.task == "fuentes":
        from . import fuentes_study
        fuentes_study.run()
        return 0
    if args.task == "frescura":
        from . import frescura_study
        frescura_study.run()
        return 0
    if args.task == "xg":
        from . import xg_study
        xg_study.run()
        return 0
    if args.task == "candidatas":
        from . import candidatas_study
        candidatas_study.run()
        return 0
    if args.task == "mejoras":
        import os
        from . import mejoras_study
        mejoras_study.run(os.environ.get("MEJORAS_PARTS", "all"))
        return 0
    if args.task in ("backtest", "tune"):
        log.info("backtest: %s", pipeline.backtest(do_tune=args.task == "tune"))
    if args.task in ("all", "predict"):
        log.info("predict: %s", pipeline.predict())
    if args.task in ("all", "site", "backtest", "tune", "evaluate", "predict"):
        pipeline.build_site(status)
        log.info("web actualizada")
    db.dump()
    return 0


if __name__ == "__main__":
    sys.exit(main())
