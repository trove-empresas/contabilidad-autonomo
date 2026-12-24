"""Pruebas del guardado de archivos originales (issue #32).
Solo usan contenidos ficticios en directorios temporales."""

import hashlib
import os

import pytest

from contabilidad_autonomo.originales import (
    ArchivoNoAdmitido,
    OriginalAlterado,
    guardar_original,
    reconocer_formato,
)


def _ftyp(principal, *compatibles):
    cuerpo = b"ftyp" + principal + b"\0\0\0\0" + b"".join(compatibles)
    return (len(cuerpo) + 4).to_bytes(4, "big") + cuerpo + b"resto ficticio"


PDF = b"%PDF-1.7\ncontenido ficticio\n%%EOF\n"
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00ficticio"
PNG = b"\x89PNG\r\n\x1a\nficticio"
HEIC = _ftyp(b"heic", b"mif1", b"heic")


def _archivos(carpeta):
    return sorted(p for p in carpeta.rglob("*") if p.is_file())


@pytest.mark.parametrize("contenido, formato", [
    (PDF, "pdf"), (JPG, "jpg"), (PNG, "png"), (HEIC, "heic"),
])
def test_guarda_cada_formato_sin_modificarlo(tmp_path, contenido, formato):
    o = guardar_original(contenido, f"factura.{formato}", tmp_path)
    assert (o.formato, o.nombre, o.ya_existia) == (formato, f"factura.{formato}", False)
    assert o.huella == hashlib.sha256(contenido).hexdigest()
    assert (tmp_path / o.ruta).read_bytes() == contenido
    # Un solo archivo: no quedan temporales.
    assert _archivos(tmp_path) == [tmp_path / "originales" / f"{o.huella}.{formato}"]


@pytest.mark.parametrize("contenido, formato", [
    (b"\xef\xbb\xbf\r\n" + PDF, "pdf"),
    (_ftyp(b"mif1", b"mif1", b"heic"), "heic"),
])
def test_variantes_validas_de_cabecera(contenido, formato):
    assert reconocer_formato(contenido) == formato


@pytest.mark.parametrize("contenido", [
    b"hola, soy un texto que menciona %PDF-1.7",
    b"<html></html>",
    b"PK\x03\x04 un docx o zip",
    b"GIF89a",
    _ftyp(b"avif", b"mif1", b"avif"),
    _ftyp(b"isom", b"mp42"),
    _ftyp(b"mif1", b"mif1") + b"heic",  # «heic» fuera de la cabecera no cuenta
    b"%PDF",
    b"\x00",
])
def test_rechaza_formatos_no_admitidos(tmp_path, contenido):
    with pytest.raises(ArchivoNoAdmitido, match="«factura.pdf» no es un PDF"):
        guardar_original(contenido, "factura.pdf", tmp_path)
    assert _archivos(tmp_path) == []


def test_rechaza_archivo_vacio(tmp_path):
    with pytest.raises(ArchivoNoAdmitido, match="vacío"):
        guardar_original(b"", "factura.pdf", tmp_path)


def test_extension_enganosa_se_guarda_con_la_real(tmp_path):
    o = guardar_original(JPG, "factura.pdf", tmp_path)
    assert o.formato == "jpg"
    assert o.ruta.endswith(".jpg")


def test_duplicado_avisa_y_no_escribe(tmp_path):
    primero = guardar_original(PDF, "enero.pdf", tmp_path)
    antes = (tmp_path / primero.ruta).stat()
    segundo = guardar_original(PDF, "otro nombre.pdf", tmp_path)
    assert segundo.ya_existia
    assert segundo.ruta == primero.ruta
    assert _archivos(tmp_path) == [tmp_path / primero.ruta]
    despues = (tmp_path / primero.ruta).stat()
    assert (antes.st_ino, antes.st_mtime_ns) == (despues.st_ino, despues.st_mtime_ns)


def test_mismo_nombre_con_distinto_contenido_no_se_pisa(tmp_path):
    a = guardar_original(PDF, "factura.pdf", tmp_path)
    b = guardar_original(PDF + b"otra", "factura.pdf", tmp_path)
    assert not b.ya_existia
    assert (tmp_path / a.ruta).read_bytes() == PDF
    assert (tmp_path / b.ruta).read_bytes() == PDF + b"otra"


def test_original_alterado_da_error_y_no_se_toca(tmp_path):
    o = guardar_original(PDF, "factura.pdf", tmp_path)
    (tmp_path / o.ruta).write_bytes(b"alterado")
    with pytest.raises(OriginalAlterado):
        guardar_original(PDF, "factura.pdf", tmp_path)
    assert (tmp_path / o.ruta).read_bytes() == b"alterado"


@pytest.mark.parametrize("nombre, visible", [
    ("../../fuera.pdf", "fuera.pdf"),
    ("/etc/passwd", "passwd"),
    ("..\\..\\fuera.pdf", "fuera.pdf"),
    ("C:\\Windows\\x.pdf", "x.pdf"),
    ("a\x00b\n.pdf", "ab.pdf"),
    ("..", ".."),
    ("", "sin nombre"),
    ("x" * 5000 + ".pdf", "x" * 5000 + ".pdf"),
])
def test_nombre_malicioso_no_sale_de_la_carpeta(tmp_path, nombre, visible):
    datos = tmp_path / "a" / "b" / "datos"
    o = guardar_original(PDF, nombre, datos)
    assert o.nombre == visible
    assert _archivos(tmp_path) == [datos / "originales" / f"{o.huella}.pdf"]


def test_fallo_al_escribir_no_deja_restos(tmp_path, monkeypatch):
    def falla(*_):
        raise OSError("disco lleno")

    monkeypatch.setattr(os, "fsync", falla)
    with pytest.raises(OSError, match="disco lleno"):
        guardar_original(PDF, "factura.pdf", tmp_path)
    assert _archivos(tmp_path) == []
