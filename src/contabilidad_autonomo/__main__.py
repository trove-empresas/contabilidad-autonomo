"""Arranca la app: ``python -m contabilidad_autonomo``."""

from __future__ import annotations

import argparse
import os
import socket
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import uvicorn

from contabilidad_autonomo import copias
from contabilidad_autonomo import facturas as fa
from contabilidad_autonomo.web.app import crear_app
from contabilidad_autonomo.web.seguridad import DIRECCION

PUERTO = 8765
NOMBRE_BASE = "contabilidad.sqlite3"
_RAIZ = Path(__file__).resolve().parents[2]


def carpeta_por_defecto() -> Path | None:
    """``datos/`` del proyecto, se arranque desde donde se arranque.

    ``None`` si el paquete no está dentro del proyecto: no se elige otra
    carpeta por nuestra cuenta, porque los datos acabarían en un sitio
    inesperado.
    """
    return _RAIZ / "datos" if (_RAIZ / "pyproject.toml").is_file() else None


def preparar_base(carpeta_datos: Path) -> Path:
    """Hace la copia de seguridad que toque y deja la base lista para usar.

    La copia va **antes** de abrir la base, porque abrirla puede actualizar su
    esquema. Si hay que actualizarlo, se copia aunque ya haya copia de hoy.
    """
    base = carpeta_datos / NOMBRE_BASE
    carpeta_copias = carpeta_datos / "copias"
    if base.exists():
        with closing(sqlite3.connect(base)) as con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
        if version < fa.VERSION_ESQUEMA:
            copias.copiar_base(base, carpeta_copias, motivo="arranque")
        else:
            copias.copia_al_arrancar(base, carpeta_copias)
    fa.abrir(base).close()
    return base


def reservar_puerto(puerto: int) -> socket.socket:
    """Reserva el puerto solo en este equipo; ``OSError`` si está ocupado."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "posix":  # en Windows permitiría dos apps en un puerto
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((DIRECCION, puerto))
        s.listen()  # sin esto, Linux deja que otra app reserve el mismo puerto
    except BaseException:
        s.close()
        raise
    return s


def _puerto(texto: str) -> int:
    puerto = int(texto)
    if not 0 <= puerto <= 65535:
        raise ValueError(texto)
    return puerto


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="contabilidad-autonomo",
        description="Abre la app de contabilidad en este equipo.")
    parser.add_argument("--puerto", type=_puerto, default=PUERTO,
                        help=f"puerto local (por defecto, {PUERTO})")
    parser.add_argument("--datos", type=Path, default=carpeta_por_defecto(),
                        help="carpeta de datos (por defecto, datos/ del proyecto)")
    args = parser.parse_args(argv)
    if args.datos is None:
        parser.error("no encuentro la carpeta del proyecto; "
                     "indica dónde están los datos con --datos")

    # El puerto va primero: si la app ya está abierta, no se toca la base.
    try:
        enchufe = reservar_puerto(args.puerto)
    except OSError as e:
        print(f"No se puede usar el puerto {args.puerto} ({e.strerror}). "
              f"Quizá la app ya está abierta: prueba http://{DIRECCION}:{args.puerto}. "
              "Si no, elige otro con --puerto.", file=sys.stderr)
        return 1

    with closing(enchufe):
        try:
            base = preparar_base(args.datos)
        except (OSError, sqlite3.Error, RuntimeError) as e:
            print(f"No se puede preparar la base de datos en {args.datos}: {e}",
                  file=sys.stderr)
            return 1
        print(f"App abierta en http://{DIRECCION}:{enchufe.getsockname()[1]}\n"
              f"Datos en {args.datos}\nPara cerrarla, pulsa Ctrl+C.", flush=True)
        config = uvicorn.Config(crear_app(base), log_level="warning")
        try:
            uvicorn.Server(config).run(sockets=[enchufe])
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
