"""Prueba de navegador contra la app real, arrancada con su comando."""

import re
import subprocess
import sys
from contextlib import closing
from datetime import date
from decimal import Decimal as D

import pytest

from contabilidad_autonomo import facturas as fa
from contabilidad_autonomo.__main__ import NOMBRE_BASE


@pytest.fixture
def url(tmp_path):
    with closing(fa.abrir(tmp_path / NOMBRE_BASE)) as con:
        for fecha, tipo, numero, total, estado in (
            (date(2025, 11, 3), fa.RECIBIDA, "R-2025-9", "60.50", fa.CONFIRMADA),
            (date(2026, 1, 20), fa.EMITIDA, "E-2026-1", "1060.00", fa.CONFIRMADA),
            (date(2026, 2, 15), fa.RECIBIDA, "R-2026-7", "121.00", fa.PENDIENTE),
        ):
            fa.crear(con, fa.Factura(
                tipo=tipo, emisor_nombre="Proveedor Ficticio SL",
                emisor_nif="B00000000", receptor_nombre="Cliente Ficticio SA",
                receptor_nif="00000000T", fecha=fecha, numero=numero,
                total=D(total), confianza_extraccion=D("0.95"), estado=estado))
    proceso = subprocess.Popen(
        [sys.executable, "-m", "contabilidad_autonomo",
         "--datos", str(tmp_path), "--puerto", "0"],
        stdout=subprocess.PIPE, text=True)
    try:
        linea = proceso.stdout.readline()
        yield re.search(r"http://\S+", linea).group()
    finally:
        proceso.terminate()
        proceso.wait(timeout=10)
        proceso.stdout.close()


def test_ver_las_facturas_y_cambiar_de_anio(page, url):
    errores = []
    page.on("console", lambda m: errores.append(m.text) if m.type == "error" else None)
    page.goto(url)
    assert page.locator("h1").inner_text() == "Facturas de 2026"
    assert page.locator("tbody tr").count() == 2
    pendiente = page.locator("tr", has_text="R-2026-7").locator(".estado")
    assert pendiente.inner_text() == "Pendiente"
    # La hoja de estilo se ha cargado de verdad (la política de seguridad la permite).
    assert pendiente.evaluate("e => getComputedStyle(e).paddingLeft") == "8px"

    page.get_by_role("link", name="2025").click()
    assert page.locator("h1").inner_text() == "Facturas de 2025"
    assert "R-2025-9" in page.locator("tbody").inner_text()
    assert [e for e in errores if "favicon" not in e] == []
