"""Punto de entrada clásico.

Equivale a `python -m vd download`. Se mantiene para no romper accesos
directos (`python main.py`) ni el menú de `descargador.bat`.
"""

from __future__ import annotations

import sys

from vd.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["download", *sys.argv[1:]]))
