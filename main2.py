"""Punto de entrada clásico.

Ahora la tecnología de la página se detecta automáticamente, así que equivale
a `python -m vd download`.
"""

from __future__ import annotations

import sys

from vd.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["download", *sys.argv[1:]]))
