"""Guardar, corregir y confirmar facturas (v1, issue #42). Núcleo, sin pantalla.

* ``guardar_nueva`` decide con las reglas de ``pendientes`` si una factura
  entra confirmada o queda pendiente. No se fía del estado que traiga.
* ``corregir`` cambia datos de una factura. Siempre la deja pendiente: quien la
  corrige debe confirmarla después, también si ya estaba confirmada.
* ``confirmar`` la da por buena, salvo que falte un campo clave. Lo demás
  (importes que no cuadran, NIF dudoso…) no lo impide, pero se devuelve como
  aviso: la confirmación del usuario manda.

Cada corrección guarda el valor anterior en la tabla ``correcciones``. Todo va
en una sola transacción: o se guarda entero, o no cambia nada.

La tabla se crea aquí, la primera vez que hace falta, y no como migración de
``facturas``: la versión 2 del esquema ya la usa una PR abierta (#28) y dos
«versión 2» distintas serían incompatibles. Solo añade una tabla vacía.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from contabilidad_autonomo import facturas as fa
from contabilidad_autonomo import pendientes as pe
from contabilidad_autonomo.facturas import Factura, LineaIva

_TEXTOS = ("tipo", "emisor_nombre", "emisor_nif", "receptor_nombre",
           "receptor_nif", "numero", "concepto")
_IMPORTES = {"total": "total_cent", "retencion_irpf": "retencion_irpf_cent"}
# Lo que el usuario puede corregir. La confianza, el estado y el archivo
# original no se tocan a mano.
CORREGIBLES = frozenset(
    (*_TEXTOS, *_IMPORTES, "fecha", "clasificacion_iva", "lineas"))

_TABLA = """
    CREATE TABLE IF NOT EXISTS correcciones (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        factura_id INTEGER NOT NULL REFERENCES facturas(id) ON DELETE CASCADE,
        momento TEXT NOT NULL,
        campo TEXT NOT NULL,
        anterior TEXT,
        nuevo TEXT
    )
"""


class FaltanDatos(ValueError):
    """No se puede confirmar: faltan campos clave (en ``campos``)."""

    def __init__(self, campos: list[str]) -> None:
        super().__init__("No se puede confirmar; falta: " + ", ".join(campos))
        self.campos = campos


@dataclass(frozen=True)
class Revisada:
    """Factura tal como queda y lo que conviene revisar en ella."""

    factura: Factura
    motivos: tuple[str, ...]


@dataclass(frozen=True)
class Correccion:
    momento: datetime
    campo: str
    anterior: str | None  # como texto; el desglose de IVA, como JSON
    nuevo: str | None


@contextmanager
def _transaccion(con: sqlite3.Connection) -> Iterator[None]:
    # IMMEDIATE: nadie más puede escribir entre que se lee y se guarda.
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.commit()
    except BaseException:
        con.rollback()
        raise


def _leer(con: sqlite3.Connection, id_: int) -> Factura:
    f = fa.leer(con, id_)
    if f is None:
        raise KeyError(f"No existe la factura {id_}")
    return f


def motivos(con: sqlite3.Connection, f: Factura,
            umbral: Decimal | None = None) -> tuple[str, ...]:
    """Motivos de ``pendientes`` para ``f``, con lo ya confirmado en la base.

    Sin ``umbral`` se usa el configurado en ``UMBRAL_CONFIANZA``.
    """
    umbral = pe.umbral_confianza() if umbral is None else umbral
    return tuple(pe.motivos_pendiente(f, pe.clasificaciones_conocidas(con), umbral))


def guardar_nueva(con: sqlite3.Connection, f: Factura,
                  umbral: Decimal | None = None) -> Revisada:
    """Guarda una factura nueva, confirmada solo si no hay ningún motivo."""
    por_revisar = motivos(con, f, umbral)
    estado = fa.PENDIENTE if por_revisar else fa.CONFIRMADA
    return Revisada(fa.crear(con, replace(f, estado=estado)), por_revisar)


def _comprobar(cambios: Mapping[str, Any]) -> None:
    desconocidos = set(cambios) - CORREGIBLES
    if desconocidos:
        raise ValueError(f"No se puede corregir: {', '.join(sorted(desconocidos))}")
    for campo, valor in cambios.items():
        if campo in _IMPORTES:
            fa.a_centimos(valor)
        elif campo == "fecha":
            if not isinstance(valor, date) or isinstance(valor, datetime):
                raise TypeError("La fecha debe ser date, sin hora.")
        elif campo == "lineas":
            for linea in valor:
                _comprobar_linea(linea)
        elif not (isinstance(valor, str)
                  or (campo == "clasificacion_iva" and valor is None)):
            raise TypeError(f"{campo} debe ser texto.")
        elif campo == "tipo" and valor not in (fa.EMITIDA, fa.RECIBIDA):
            raise ValueError(f"Tipo de factura desconocido: {valor!r}")


def _comprobar_linea(linea: LineaIva) -> None:
    if not isinstance(linea, LineaIva):
        raise TypeError("Cada línea del desglose debe ser LineaIva.")
    fa.a_centimos(linea.base)
    fa.a_centimos(linea.cuota)
    if not isinstance(linea.tipo_iva, Decimal):
        raise TypeError("El tipo de IVA debe ser Decimal, no float ni str.")
    if not linea.tipo_iva.is_finite() or not 0 <= linea.tipo_iva <= 100:
        raise ValueError(f"Tipo de IVA fuera de 0-100: {linea.tipo_iva}")


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, tuple):
        return json.dumps([{"base": str(l.base), "tipo_iva": str(l.tipo_iva),
                            "cuota": str(l.cuota)} for l in valor])
    return str(valor)


def _columna(campo: str, valor: Any) -> tuple[str, Any]:
    if campo in _IMPORTES:
        return _IMPORTES[campo], fa.a_centimos(valor)
    return campo, _texto(valor)


def corregir(con: sqlite3.Connection, id_: int, cambios: Mapping[str, Any],
             umbral: Decimal | None = None,
             ahora: datetime | None = None) -> Revisada:
    """Aplica ``cambios`` (campo -> valor nuevo) y deja la factura pendiente.

    ``lineas`` sustituye el desglose de IVA completo. Si cambia la
    clasificación, se quita su confianza: era la del valor anterior. La de la
    extracción se conserva. Si nada cambia de verdad, no se toca la factura.
    """
    cambios = dict(cambios)
    if "lineas" in cambios:
        cambios["lineas"] = tuple(cambios["lineas"])
    _comprobar(cambios)
    momento = (ahora or datetime.now()).isoformat(timespec="seconds")

    with _transaccion(con):
        antes = _leer(con, id_)
        nuevos = {c: v for c, v in cambios.items() if v != getattr(antes, c)}
        if nuevos:
            if "clasificacion_iva" in nuevos and antes.confianza_clasificacion is not None:
                nuevos["confianza_clasificacion"] = None
            if antes.estado != fa.PENDIENTE:
                nuevos["estado"] = fa.PENDIENTE
            _guardar_cambios(con, antes, nuevos, momento)
        despues = _leer(con, id_)
        resultado = Revisada(despues, motivos(con, despues, umbral))
    return resultado


def _guardar_cambios(con: sqlite3.Connection, antes: Factura,
                     nuevos: dict[str, Any], momento: str) -> None:
    con.execute(_TABLA)
    con.executemany(
        "INSERT INTO correcciones (factura_id, momento, campo, anterior, nuevo)"
        " VALUES (?,?,?,?,?)",
        [(antes.id, momento, campo, _texto(getattr(antes, campo)), _texto(valor))
         for campo, valor in nuevos.items()])
    for campo, valor in nuevos.items():
        if campo == "lineas":
            continue
        # ``columna`` sale siempre de los nombres fijos de este módulo.
        columna, dato = _columna(campo, valor)
        con.execute(f"UPDATE facturas SET {columna} = ? WHERE id = ?", (dato, antes.id))
    if "lineas" in nuevos:
        con.execute("DELETE FROM lineas_iva WHERE factura_id = ?", (antes.id,))
        con.executemany(
            "INSERT INTO lineas_iva (factura_id, base_cent, tipo_iva, cuota_cent)"
            " VALUES (?,?,?,?)",
            [(antes.id, fa.a_centimos(l.base), str(l.tipo_iva), fa.a_centimos(l.cuota))
             for l in nuevos["lineas"]])


def confirmar(con: sqlite3.Connection, id_: int,
              umbral: Decimal | None = None) -> Revisada:
    """Confirma la factura; los ``motivos`` devueltos son avisos.

    Lanza ``FaltanDatos``, sin cambiar nada, si falta algún campo clave. La
    pantalla debe enseñar antes los avisos con ``motivos``.
    """
    with _transaccion(con):
        f = _leer(con, id_)
        ausentes = pe.campos_ausentes(f)
        if ausentes:
            raise FaltanDatos(ausentes)
        avisos = motivos(con, f, umbral)
        con.execute("UPDATE facturas SET estado = ? WHERE id = ?", (fa.CONFIRMADA, id_))
    return Revisada(replace(f, estado=fa.CONFIRMADA), avisos)


def historial(con: sqlite3.Connection, id_: int) -> list[Correccion]:
    """Correcciones de la factura, de la más antigua a la más reciente."""
    existe = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'"
                         " AND name = 'correcciones'").fetchone()
    if existe is None:
        return []
    return [Correccion(datetime.fromisoformat(m), c, a, n) for m, c, a, n in con.execute(
        "SELECT momento, campo, anterior, nuevo FROM correcciones"
        " WHERE factura_id = ? ORDER BY id", (id_,))]
