"""Punto de entrada clásico del conversor.

Equivale a `python -m vd convert`.
"""

from __future__ import annotations

import sys

from vd.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["convert", *sys.argv[1:]]))
