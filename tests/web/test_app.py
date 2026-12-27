"""Pruebas de la página de facturas. Solo facturas ficticias."""

from contextlib import closing
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from contabilidad_autonomo import facturas as fa
from contabilidad_autonomo.web.app import crear_app, euros


def _factura(**kw):
    base = dict(
        tipo=fa.RECIBIDA, emisor_nombre="Proveedor Ficticio SL",
        emisor_nif="B00000000", receptor_nombre="Cliente Ficticio SA",
        receptor_nif="00000000T", fecha=date(2026, 2, 15), numero="F-001",
        total=D("1210.00"), confianza_extraccion=D("0.95"),
    )
    base.update(kw)
    return fa.Factura(**base)


@pytest.fixture
def base(tmp_path):
    return tmp_path / "app.sqlite3"


@pytest.fixture
def cliente(base):
    return TestClient(crear_app(base), base_url="http://127.0.0.1:8765")


def _guardar(base, *facturas):
    with closing(fa.abrir(base)) as con:
        for f in facturas:
            fa.crear(con, f)


def test_sin_facturas_lo_dice(cliente):
    r = cliente.get("/")
    assert r.status_code == 200
    assert "Todavía no hay ninguna factura" in r.text


def test_muestra_los_datos_y_la_contraparte_segun_el_tipo(base, cliente):
    _guardar(base, _factura())
    html = cliente.get("/").text
    for texto in ("15/02/2026", "Recibida", "F-001", "1.210,00 €", "Pendiente",
                  "Proveedor Ficticio SL"):
        assert texto in html
    assert "Cliente Ficticio SA" not in html

    _guardar(base, _factura(tipo=fa.EMITIDA, estado=fa.CONFIRMADA))
    html = cliente.get("/").text
    assert "Emitida" in html and "Confirmada" in html
    assert "Cliente Ficticio SA" in html


def test_abre_el_ultimo_anio_y_permite_cambiar(base, cliente):
    _guardar(base, _factura(fecha=date(2025, 12, 31), numero="VIEJA"),
             _factura(fecha=date(2026, 1, 1), numero="NUEVA"))
    html = cliente.get("/").text
    assert "NUEVA" in html and "VIEJA" not in html
    assert 'href="/?anio=2025"' in html
    html = cliente.get("/?anio=2025").text
    assert "VIEJA" in html and "NUEVA" not in html
    assert "No hay facturas de 2020" in cliente.get("/?anio=2020").text


@pytest.mark.parametrize("anio", ["0", "9999", "abc"])
def test_anio_imposible_se_rechaza(cliente, anio):
    assert cliente.get(f"/?anio={anio}").status_code == 422


def test_el_texto_de_una_factura_no_se_ejecuta_como_html(base, cliente):
    _guardar(base, _factura(emisor_nombre="<script>alert(1)</script>"))
    html = cliente.get("/").text
    assert "<script>" not in html and "&lt;script&gt;" in html


@pytest.mark.parametrize("host", ["web-maliciosa.example", "192.168.1.20:8765"])
def test_rechaza_peticiones_dirigidas_a_otro_dominio(base, cliente, host):
    _guardar(base, _factura())
    r = cliente.get("/", headers={"host": host})
    assert r.status_code == 400
    assert "Proveedor Ficticio" not in r.text


def test_localhost_tambien_vale(cliente):
    assert cliente.get("/", headers={"host": "localhost:8765"}).status_code == 200


def test_no_carga_nada_de_fuera_ni_se_guarda_en_el_navegador(cliente):
    r = cliente.get("/")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in r.headers
    assert cliente.get("/docs").status_code == 404
    assert cliente.get("/openapi.json").status_code == 404


@pytest.mark.parametrize("importe, texto", [
    ("0", "0,00 €"), ("0.1", "0,10 €"), ("1234567.89", "1.234.567,89 €"),
    ("-1234.50", "-1.234,50 €"),
])
def test_euros(importe, texto):
    assert euros(D(importe)) == texto
