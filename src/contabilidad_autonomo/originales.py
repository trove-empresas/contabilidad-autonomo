"""Guarda en ``datos/originales/`` el archivo original de cada factura (issue #32).

Reglas de este módulo:

* El archivo se guarda tal cual llega, byte a byte.
* El formato se reconoce por el **contenido**, nunca por la extensión.
* El nombre en disco es la huella SHA-256 del contenido más la extensión del
  formato real. Así, el mismo archivo subido dos veces se detecta sin consultar
  la base de datos, y el nombre que trae el archivo nunca forma parte de una
  ruta: no puede servir para escribir fuera de la carpeta.
* **Nunca se sobrescribe ni se borra** un original ya guardado.

Solo se mira la firma inicial del archivo: que se reconozca como PDF o foto no
garantiza que esté completo o se pueda abrir. Eso se verá al leerlo.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

CARPETA_ORIGINALES = "originales"

# Marcas de HEIC (foto HEVC) en la cabecera de un archivo ISO-BMFF. «mif1» por
# sí sola no basta: también la llevan otros formatos, como AVIF.
_MARCAS_HEIC = {b"heic", b"heix", b"heim", b"heis"}


class ArchivoNoAdmitido(ValueError):
    """El archivo está vacío o no es PDF, JPG, PNG ni HEIC."""


class OriginalAlterado(RuntimeError):
    """El original ya guardado no coincide con su huella: está dañado o cambiado."""


@dataclass(frozen=True)
class Original:
    ruta: str  # relativa a la carpeta de datos, con «/»; sirve para ``ruta_archivo``
    formato: str  # "pdf", "jpg", "png" o "heic"
    huella: str  # SHA-256 en hexadecimal
    nombre: str  # nombre con el que llegó; solo para mostrarlo
    ya_existia: bool  # True: ese mismo archivo ya se había subido


def reconocer_formato(contenido: bytes) -> str | None:
    """Formato según el contenido, o ``None`` si no es ninguno de los admitidos."""
    if contenido.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    # Algunos programas dejan una marca BOM o saltos de línea antes de «%PDF-».
    if contenido[:1024].removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"%PDF-"):
        return "pdf"
    if contenido[4:8] == b"ftyp":
        # Caja «ftyp»: tamaño(4) «ftyp»(4) marca(4) versión(4) compatibles(4 c/u)
        fin = min(int.from_bytes(contenido[:4], "big"), len(contenido), 1024)
        marcas = {contenido[8:12]}
        marcas.update(contenido[i:i + 4] for i in range(16, fin - 3, 4))
        if marcas & _MARCAS_HEIC:
            return "heic"
    return None


def _nombre_para_mostrar(nombre: str) -> str:
    """Último tramo del nombre (rutas de Unix o Windows), sin caracteres invisibles."""
    ultimo = nombre.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in ultimo if c.isprintable()).strip() or "sin nombre"


def _comprobar_intacto(destino: Path, huella: str) -> None:
    if hashlib.sha256(destino.read_bytes()).hexdigest() != huella:
        raise OriginalAlterado(
            f"El archivo guardado {destino.name} está dañado o se ha modificado. "
            "No se ha tocado: revísalo antes de volver a subir la factura."
        )


def guardar_original(contenido: bytes, nombre: str, carpeta_datos: Path | str) -> Original:
    """Guarda ``contenido`` y devuelve dónde ha quedado.

    Si ese mismo archivo ya estaba, no escribe nada y devuelve
    ``ya_existia=True`` para que se avise al usuario.
    """
    visible = _nombre_para_mostrar(nombre)
    if not contenido:
        raise ArchivoNoAdmitido(f"«{visible}» está vacío.")
    formato = reconocer_formato(contenido)
    if formato is None:
        raise ArchivoNoAdmitido(
            f"«{visible}» no es un PDF ni una foto JPG, PNG o HEIC."
        )

    huella = hashlib.sha256(contenido).hexdigest()
    ruta = f"{CARPETA_ORIGINALES}/{huella}.{formato}"
    destino = Path(carpeta_datos) / ruta
    if destino.exists():
        _comprobar_intacto(destino, huella)
        return Original(ruta, formato, huella, visible, ya_existia=True)

    # Se escribe aparte y se le da el nombre definitivo al final: un corte a
    # medias no deja un original incompleto que parezca bueno.
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, temporal = tempfile.mkstemp(prefix=".subiendo-", dir=destino.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contenido)
            f.flush()
            os.fsync(f.fileno())
        # Si otra subida simultánea se adelanta, solo puede haber dejado los
        # mismos bytes, porque el nombre es la huella del contenido.
        os.replace(temporal, destino)
    except BaseException:
        Path(temporal).unlink(missing_ok=True)
        raise
    return Original(ruta, formato, huella, visible, ya_existia=False)
