"""Lee la configuración local: el archivo ``.env`` y las variables del sistema.

``.env`` puede contener la clave de la IA, así que **ningún error muestra su
contenido**: solo el número de línea. Tampoco se copia nada a ``os.environ``,
para que la clave no pase a otros programas que la app pueda abrir.

Una línea que no se entiende es un error, no se ignora: un umbral mal escrito
no debe dejar de aplicarse sin avisar.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

VARIABLES = ("ANTHROPIC_API_KEY", "UMBRAL_CONFIANZA")

_RAIZ = Path(__file__).resolve().parents[2]


class ErrorConfiguracion(ValueError):
    """``.env`` no se puede leer o tiene una línea mal escrita."""


def ruta_env() -> Path | None:
    """``.env`` del proyecto, se arranque desde donde se arranque.

    ``None`` si el paquete no está dentro del proyecto.
    """
    return _RAIZ / ".env" if (_RAIZ / "pyproject.toml").is_file() else None


def leer_env(ruta: Path) -> dict[str, str]:
    """Variables definidas en ``ruta``; vacío si el archivo no existe."""
    try:
        # utf-8-sig: el Bloc de notas de Windows puede añadir una marca inicial.
        texto = ruta.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    except UnicodeDecodeError:
        # «from None»: el error original lleva dentro el contenido del archivo.
        raise ErrorConfiguracion(
            "No se puede leer .env: guárdalo como texto UTF-8.") from None
    except OSError as e:
        raise ErrorConfiguracion(f"No se puede leer .env: {e.strerror}.") from None

    valores: dict[str, str] = {}
    for numero, linea in enumerate(texto.split("\n"), start=1):
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        nombre, igual, valor = linea.partition("=")
        nombre, valor = nombre.strip(), valor.strip()
        if not igual:
            raise _error(numero, "falta el signo «=»; se espera NOMBRE=valor")
        if nombre not in VARIABLES:
            raise _error(numero, "nombre de variable desconocido; se admiten "
                         + " y ".join(VARIABLES))
        if nombre in valores:
            raise _error(numero, f"{nombre} está repetida")
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1].strip()
        if any(c.isspace() or c in "\"'" for c in valor):
            raise _error(numero, f"el valor de {nombre} tiene espacios o comillas "
                         "sueltas; los comentarios van en su propia línea")
        valores[nombre] = valor
    return valores


def _error(numero: int, problema: str) -> ErrorConfiguracion:
    return ErrorConfiguracion(f"Error en la línea {numero} de .env: {problema}.")


def cargar(entorno: Mapping[str, str] | None = None) -> dict[str, str]:
    """Configuración vigente: lo definido en el sistema manda sobre ``.env``.

    Una variable del sistema en blanco cuenta como no definida; si no, taparía
    el valor de ``.env`` sin que nadie lo notara.
    """
    entorno = os.environ if entorno is None else entorno
    ruta = ruta_env()
    valores = leer_env(ruta) if ruta else {}
    for nombre in VARIABLES:
        if entorno.get(nombre, "").strip():
            valores[nombre] = entorno[nombre]
    return valores
