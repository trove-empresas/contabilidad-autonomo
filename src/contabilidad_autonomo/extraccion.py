"""Convierte la respuesta de la IA en una factura validada (v1, issue #33).

La IA solo lee la factura y contesta en JSON con el formato de ``ESQUEMA``.
Aquí, con código determinista y sin llamar a la IA, se comprueba esa respuesta
y se convierte en ``Factura``. No se suma, deduce ni corrige ningún dato.

Hay dos clases de problema, y se tratan distinto:

* **La respuesta no cumple el formato** (no es JSON, falta o sobra un campo,
  confianza fuera de 0-1…): no es fiable y se rechaza entera con
  ``RespuestaInvalida``.
* **Un dato concreto no se ha leído o no se entiende** (``null``, un importe
  como «1.234,56», una fecha imposible): se anota en ``no_leidos`` con su motivo
  y el resto se conserva. Nunca se rellena con una suposición.

``Factura`` obliga a tener fecha, total, retención e importes de cada línea. Si
falta alguno, o la moneda no consta como euros, **no se crea la factura**
(``factura=None``): el usuario completa el dato partiendo de ``leidos``. Si lo
que falta es el NIF o el número, la factura se crea con ese campo vacío y las
reglas de ``pendientes`` la retienen.

La confianza es la más baja de los campos clave, y un campo clave no leído
cuenta como 0. La factura nace siempre pendiente y sin clasificación de IVA.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from contabilidad_autonomo.facturas import (
    EMITIDA,
    PENDIENTE,
    RECIBIDA,
    Factura,
    LineaIva,
)

_IMPORTE = "Importe como texto, con punto decimal y sin separador de miles: \"1234.56\"."

# Campo -> qué se pide al modelo.
_CAMPOS = {
    "emisor_nombre": "Nombre o razón social de quien emite la factura.",
    "emisor_nif": "NIF o número de IVA de quien emite, tal como aparece.",
    "receptor_nombre": "Nombre o razón social de quien recibe la factura.",
    "receptor_nif": "NIF o número de IVA de quien recibe, tal como aparece.",
    "fecha": "Fecha de expedición, como AAAA-MM-DD.",
    "numero": "Número de factura completo, con su serie.",
    "moneda": "Código ISO de tres letras de la moneda de los importes: \"EUR\".",
    "retencion_irpf": "Importe retenido de IRPF, en positivo. \"0.00\" si la factura "
                      f"no lleva retención; null solo si no se puede leer. {_IMPORTE}",
    "total": f"Total de la factura. {_IMPORTE}",
    "concepto": "Descripción breve de lo facturado.",
}
_CAMPOS_LINEA = {
    "base": f"Base imponible de este tipo de IVA. {_IMPORTE}",
    "tipo_iva": "Porcentaje de IVA como texto: \"21\". \"0\" si no se aplica IVA.",
    "cuota": f"Cuota de IVA. \"0.00\" si no se aplica IVA. {_IMPORTE}",
}
# Los que cuentan para la confianza (docs/decisiones.md). Los nombres y el
# concepto no son campos clave.
_CLAVE = {"emisor_nif", "receptor_nif", "fecha", "numero", "moneda",
          "retencion_irpf", "total"}
# Sin ellos no se puede construir una ``Factura`` sin inventar algo.
_IMPRESCINDIBLES = {"fecha", "moneda", "retencion_irpf", "total"}


def _objeto(propiedades: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": propiedades,
            "required": list(propiedades), "additionalProperties": False}


def _campo(descripcion: str) -> dict[str, Any]:
    return _objeto({
        "valor": {"type": ["string", "null"],
                  "description": f"{descripcion} null si no aparece o no se lee."},
        "confianza": {"type": "number", "description": "Seguridad en la lectura, de 0 a 1."},
    })


# Formato exacto (JSON Schema) que se pide al modelo.
ESQUEMA: dict[str, Any] = _objeto({
    **{nombre: _campo(texto) for nombre, texto in _CAMPOS.items()},
    "lineas": {
        "type": "array",
        "description": "Desglose de IVA: un elemento por cada tipo. Vacío si no se lee.",
        "items": _objeto({n: _campo(t) for n, t in _CAMPOS_LINEA.items()}),
    },
})


class RespuestaInvalida(ValueError):
    """La respuesta de la IA no cumple el formato pedido: no se usa nada de ella."""


@dataclass(frozen=True)
class NoLeido:
    campo: str  # p. ej. "fecha" o "lineas[0].base"
    motivo: str


@dataclass(frozen=True)
class Extraccion:
    factura: Factura | None  # None si falta algo imprescindible (ver cabecera)
    no_leidos: tuple[NoLeido, ...]
    # Lo leído, para que el usuario complete lo que falte. Mismos nombres que
    # ``ESQUEMA``; ``None`` en lo no leído.
    leidos: dict[str, Any]


def _sin_repetidos(pares: list[tuple[str, Any]]) -> dict[str, Any]:
    claves = [clave for clave, _ in pares]
    if len(set(claves)) != len(claves):
        raise ValueError("hay campos repetidos")
    return dict(pares)


def _constante_no_admitida(texto: str) -> Any:
    raise ValueError(f"{texto} no es un número admitido")


def _leer_json(respuesta: str) -> Any:
    try:
        return json.loads(respuesta, parse_float=Decimal,
                          parse_constant=_constante_no_admitida,
                          object_pairs_hook=_sin_repetidos)
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise RespuestaInvalida(f"La respuesta no es un JSON válido: {error}") from None


def _exigir_claves(objeto: Any, claves: Any, donde: str) -> None:
    if not isinstance(objeto, dict):
        raise RespuestaInvalida(f"{donde}: se esperaba un objeto.")
    faltan, sobran = set(claves) - set(objeto), set(objeto) - set(claves)
    if faltan or sobran:
        raise RespuestaInvalida(
            f"{donde}: faltan {sorted(faltan)} y sobran {sorted(sobran)}.")


def _importe(texto: str) -> Decimal:
    # 12 cifras enteras: de sobra, y cabe en los céntimos enteros de la base.
    if not re.fullmatch(r"-?[0-9]{1,12}(\.[0-9]{1,2})?", texto):
        raise ValueError(f"importe no reconocido: {texto!r}")
    return Decimal(texto)


def _porcentaje(texto: str) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,2})?", texto) or Decimal(texto) > 100:
        raise ValueError(f"porcentaje no reconocido: {texto!r}")
    return Decimal(texto)


def _retencion(texto: str) -> Decimal:
    valor = _importe(texto)
    # En una rectificativa puede ser negativa de verdad, pero también puede ser
    # solo el signo «−» con que se imprime: no se adivina.
    if valor < 0:
        raise ValueError(f"retención con signo negativo: {texto!r}")
    return valor


def _fecha(texto: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", texto):
        raise ValueError(f"fecha no reconocida: {texto!r}")
    try:
        return date.fromisoformat(texto)
    except ValueError:
        raise ValueError(f"fecha imposible: {texto!r}") from None


def _moneda(texto: str) -> str:
    if not re.fullmatch(r"[A-Z]{3}", texto):
        raise ValueError(f"moneda no reconocida: {texto!r}")
    return texto


_CONVERTIR = {"fecha": _fecha, "moneda": _moneda, "retencion_irpf": _retencion,
              "total": _importe, "base": _importe, "cuota": _importe,
              "tipo_iva": _porcentaje}


def _leer_campo(bruto: Any, nombre: str, ruta: str,
                no_leidos: list[NoLeido]) -> tuple[Any, Decimal]:
    """Valor (``None`` si no se ha leído) y confianza (0 si no se ha leído)."""
    _exigir_claves(bruto, ("valor", "confianza"), ruta)
    valor, confianza = bruto["valor"], bruto["confianza"]
    if isinstance(confianza, bool) or not isinstance(confianza, (int, Decimal)):
        raise RespuestaInvalida(f"{ruta}: la confianza no es un número.")
    if not 0 <= confianza <= 1:
        raise RespuestaInvalida(f"{ruta}: la confianza debe estar entre 0 y 1.")
    if valor is not None and not isinstance(valor, str):
        raise RespuestaInvalida(f"{ruta}: el valor debe ser texto o null.")

    texto = (valor or "").strip()
    if not texto:
        no_leidos.append(NoLeido(ruta, "no aparece o no se puede leer"))
        return None, Decimal(0)
    try:
        return _CONVERTIR.get(nombre, str)(texto), Decimal(confianza)
    except ValueError as error:
        no_leidos.append(NoLeido(ruta, str(error)))
        return None, Decimal(0)


def interpretar(respuesta: str, tipo: str, ruta_archivo: str = "") -> Extraccion:
    """Valida la respuesta de la IA y la convierte en factura pendiente.

    ``tipo`` (emitida o recibida) lo indica el usuario al subir el archivo; no
    se pregunta a la IA. Lanza ``RespuestaInvalida`` si no cumple el formato.
    """
    if tipo not in (EMITIDA, RECIBIDA):
        raise ValueError(f"Tipo de factura desconocido: {tipo!r}")
    datos = _leer_json(respuesta)
    _exigir_claves(datos, ESQUEMA["properties"], "respuesta")
    if not isinstance(datos["lineas"], list):
        raise RespuestaInvalida("lineas: se esperaba una lista.")

    no_leidos: list[NoLeido] = []
    leidos: dict[str, Any] = {}
    confianzas: list[Decimal] = []
    for nombre in _CAMPOS:
        leidos[nombre], confianza = _leer_campo(datos[nombre], nombre, nombre, no_leidos)
        if nombre in _CLAVE:
            confianzas.append(confianza)

    lineas: list[dict[str, Any]] = []
    for i, bruta in enumerate(datos["lineas"]):
        _exigir_claves(bruta, _CAMPOS_LINEA, f"lineas[{i}]")
        linea = {}
        for nombre in _CAMPOS_LINEA:
            linea[nombre], confianza = _leer_campo(
                bruta[nombre], nombre, f"lineas[{i}].{nombre}", no_leidos)
            confianzas.append(confianza)
        lineas.append(linea)
    if not lineas:
        no_leidos.append(NoLeido("lineas", "no aparece o no se puede leer"))
        confianzas.append(Decimal(0))
    leidos["lineas"] = tuple(lineas)

    # La app solo trabaja en euros: otra moneda se sumaría como si lo fuera.
    if leidos["moneda"] not in (None, "EUR"):
        no_leidos.append(NoLeido(
            "moneda", f"los importes están en {leidos['moneda']}, no en euros"))

    completa = (leidos["moneda"] == "EUR"
                and all(leidos[c] is not None for c in _IMPRESCINDIBLES)
                and all(v is not None for linea in lineas for v in linea.values()))
    factura = None
    if completa:
        factura = Factura(
            tipo=tipo,
            emisor_nombre=leidos["emisor_nombre"] or "",
            emisor_nif=leidos["emisor_nif"] or "",
            receptor_nombre=leidos["receptor_nombre"] or "",
            receptor_nif=leidos["receptor_nif"] or "",
            fecha=leidos["fecha"],
            numero=leidos["numero"] or "",
            total=leidos["total"],
            confianza_extraccion=min(confianzas),
            lineas=tuple(LineaIva(**linea) for linea in lineas),
            retencion_irpf=leidos["retencion_irpf"],
            concepto=leidos["concepto"] or "",
            estado=PENDIENTE,
            ruta_archivo=ruta_archivo,
        )
    return Extraccion(factura, tuple(no_leidos), leidos)
