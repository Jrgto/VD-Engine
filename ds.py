"""Descarga directa sin preguntas (mejor calidad).

Equivale a `python -m vd download -y`.
"""

from __future__ import annotations

import sys

from vd.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["download", "-y", *sys.argv[1:]]))
