"""Pruebas de guardar, corregir y confirmar facturas (issue #42).
Solo facturas ficticias: NIF y nombres inventados."""

import json
import sqlite3
from datetime import date, datetime
from decimal import Decimal as D

import pytest

from contabilidad_autonomo import facturas as fa
from contabilidad_autonomo import pendientes as pe
from contabilidad_autonomo import revision as re_

AHORA = datetime(2026, 3, 1, 10, 30)


def _factura(**kw):
    base = dict(
        tipo=fa.RECIBIDA, emisor_nombre="Proveedor Ficticio SL",
        emisor_nif="A58818501", receptor_nombre="Autónomo Ficticio",
        receptor_nif="12345678Z", fecha=date(2026, 2, 15), numero="F-001",
        total=D("121.00"), confianza_extraccion=D("0.95"),
        lineas=(fa.LineaIva(D("100.00"), D("21"), D("21.00")),),
        clasificacion_iva="general", confianza_clasificacion=D("0.95"),
    )
    base.update(kw)
    return fa.Factura(**base)


@pytest.fixture
def ruta(tmp_path):
    return tmp_path / "app.sqlite3"


@pytest.fixture
def con(ruta, monkeypatch):
    monkeypatch.delenv("UMBRAL_CONFIANZA", raising=False)
    c = fa.abrir(ruta)
    yield c
    c.close()


def _volcado(ruta):
    """Todo el contenido guardado, visto desde otra conexión."""
    otra = sqlite3.connect(ruta)
    try:
        return list(otra.iterdump())
    finally:
        otra.close()


# --- Guardar -----------------------------------------------------------------

def test_guardar_sin_motivos_queda_confirmada(con):
    r = re_.guardar_nueva(con, _factura(estado=fa.PENDIENTE))
    assert r.motivos == ()
    assert fa.leer(con, r.factura.id).estado == fa.CONFIRMADA


@pytest.mark.parametrize("kw, texto", [
    ({"confianza_extraccion": D("0.5")}, "umbral"),
    ({"total": D("130.00")}, "no cuadran"),
    ({"emisor_nif": "A58818502"}, "NIF del emisor"),
    ({"numero": ""}, "falta: número"),
    ({"clasificacion_iva": "exenta"}, "primera vez"),
])
def test_guardar_con_motivos_queda_pendiente_aunque_diga_confirmada(con, kw, texto):
    r = re_.guardar_nueva(con, _factura(estado=fa.CONFIRMADA, **kw))
    assert any(texto in m for m in r.motivos)
    guardada = fa.leer(con, r.factura.id)
    assert guardada.estado == fa.PENDIENTE
    assert pe.para_calculo([guardada]) == []


def test_guardar_usa_el_umbral_configurado(con, monkeypatch):
    monkeypatch.setenv("UMBRAL_CONFIANZA", "0.99")
    assert re_.guardar_nueva(con, _factura()).factura.estado == fa.PENDIENTE


def test_clasificacion_especial_confirmada_ya_no_deja_pendiente_la_siguiente(con):
    primera = re_.guardar_nueva(con, _factura(clasificacion_iva="exenta"))
    assert primera.factura.estado == fa.PENDIENTE
    re_.confirmar(con, primera.factura.id)
    segunda = re_.guardar_nueva(con, _factura(clasificacion_iva="exenta", numero="F-002"))
    assert segunda.factura.estado == fa.CONFIRMADA


# --- Corregir ----------------------------------------------------------------

def test_corregir_todos_los_campos_y_conservar_lo_leido(con):
    original = re_.guardar_nueva(con, _factura(numero="")).factura
    lineas = (fa.LineaIva(D("200.00"), D("21"), D("42.00")),
              fa.LineaIva(D("10.00"), D("10"), D("1.00")))
    cambios = dict(
        tipo=fa.EMITIDA, emisor_nombre="Otro Ficticio", emisor_nif="12345678Z",
        receptor_nombre="Cliente Ficticio", receptor_nif="A58818501",
        fecha=date(2026, 3, 2), numero="F-009", total=D("223.00"),
        retencion_irpf=D("30.00"), concepto="Corregido",
        clasificacion_iva="reducido", lineas=lineas)
    assert set(cambios) == re_.CORREGIBLES
    r = re_.corregir(con, original.id, cambios, ahora=AHORA)

    leida = fa.leer(con, original.id)
    assert leida == r.factura
    assert {c: getattr(leida, c) for c in cambios} == cambios
    assert leida.estado == fa.PENDIENTE and r.motivos == ()
    assert leida.confianza_extraccion == original.confianza_extraccion
    assert leida.confianza_clasificacion is None

    pasos = {c.campo: c for c in re_.historial(con, original.id)}
    assert set(pasos) == set(cambios) | {"confianza_clasificacion"}
    assert D(pasos["total"].anterior) == D("121")
    assert pasos["numero"].anterior == "" and pasos["numero"].nuevo == "F-009"
    assert pasos["fecha"].anterior == "2026-02-15"
    assert [D(l["base"]) for l in json.loads(pasos["lineas"].anterior)] == [D("100")]
    assert pasos["confianza_clasificacion"].anterior == "0.95"
    assert all(p.momento == AHORA for p in pasos.values())


def test_corregir_una_confirmada_la_devuelve_a_pendiente(con):
    f = re_.guardar_nueva(con, _factura()).factura
    r = re_.corregir(con, f.id, {"concepto": "Otro"})
    assert r.factura.estado == fa.PENDIENTE
    assert pe.para_calculo(fa.listar(con, 2026)) == []
    assert [(c.campo, c.anterior) for c in re_.historial(con, f.id)] == [
        ("concepto", ""), ("estado", "confirmada")]


def test_corregir_sin_cambios_reales_no_toca_nada(con, ruta):
    f = re_.guardar_nueva(con, _factura()).factura
    antes = _volcado(ruta)
    r = re_.corregir(con, f.id, {"total": D("121"), "lineas": list(f.lineas)})
    assert r.factura.estado == fa.CONFIRMADA
    assert _volcado(ruta) == antes and re_.historial(con, f.id) == []


def test_historial_acumula_correcciones_sucesivas(con):
    f = re_.guardar_nueva(con, _factura()).factura
    for numero in ("A", "B"):
        re_.corregir(con, f.id, {"numero": numero})
    assert [(c.anterior, c.nuevo) for c in re_.historial(con, f.id)
            if c.campo == "numero"] == [("F-001", "A"), ("A", "B")]


@pytest.mark.parametrize("tabla", ["facturas", "lineas_iva"])
def test_fallo_a_mitad_de_la_correccion_no_deja_nada_a_medias(con, ruta, tabla):
    f = re_.guardar_nueva(con, _factura()).factura
    accion = "UPDATE OF total_cent" if tabla == "facturas" else "INSERT"
    con.execute(f"CREATE TRIGGER fallo BEFORE {accion} ON {tabla}"
                " BEGIN SELECT RAISE(ABORT, 'fallo simulado'); END")
    con.commit()
    antes = _volcado(ruta)
    with pytest.raises(sqlite3.IntegrityError, match="fallo simulado"):
        re_.corregir(con, f.id, {
            "numero": "F-777", "total": D("242.00"),
            "lineas": [fa.LineaIva(D("200.00"), D("21"), D("42.00"))]})
    assert not con.in_transaction
    assert _volcado(ruta) == antes and fa.leer(con, f.id) == f


@pytest.mark.parametrize("cambios, error", [
    ({"estado": "confirmada"}, ValueError),
    ({"confianza_extraccion": D("1")}, ValueError),
    ({"ruta_archivo": "otra"}, ValueError),
    ({"tipo": "otra"}, ValueError),
    ({"total": 10.5}, TypeError),
    ({"total": D("1.005")}, ValueError),
    ({"fecha": "2026-01-01"}, TypeError),
    ({"fecha": AHORA}, TypeError),
    ({"numero": None}, TypeError),
    ({"lineas": [("100", "21", "21")]}, TypeError),
    ({"lineas": [fa.LineaIva(D("1"), D("NaN"), D("0"))]}, ValueError),
    ({"lineas": [fa.LineaIva(D("1"), D("-21"), D("0"))]}, ValueError),
    ({"lineas": [fa.LineaIva(D("1"), 21.0, D("0"))]}, TypeError),
])
def test_correccion_invalida_se_rechaza_entera(con, ruta, cambios, error):
    f = re_.guardar_nueva(con, _factura()).factura
    antes = _volcado(ruta)
    with pytest.raises(error):
        re_.corregir(con, f.id, {"concepto": "no debe guardarse", **cambios})
    assert _volcado(ruta) == antes


# --- Confirmar ---------------------------------------------------------------

def test_no_se_confirma_si_falta_un_campo_clave(con):
    f = re_.guardar_nueva(con, _factura(numero=" ", clasificacion_iva=None)).factura
    with pytest.raises(re_.FaltanDatos) as e:
        re_.confirmar(con, f.id)
    assert e.value.campos == ["número", "clasificación de IVA"]
    assert fa.leer(con, f.id).estado == fa.PENDIENTE


def test_confirmar_avisa_de_lo_que_no_cuadra_pero_lo_permite(con):
    f = re_.guardar_nueva(con, _factura(total=D("130.00"))).factura
    r = re_.confirmar(con, f.id)
    assert len(r.motivos) == 1 and "no cuadran" in r.motivos[0]
    assert r.factura == fa.leer(con, f.id)
    assert pe.para_calculo([r.factura]) == [r.factura]


def test_corregir_y_confirmar_de_principio_a_fin(con, ruta):
    f = re_.guardar_nueva(con, _factura(numero="", total=D("112.00"))).factura
    assert re_.corregir(con, f.id, {"numero": "F-1", "total": D("121.00")}).motivos == ()
    assert re_.confirmar(con, f.id).motivos == ()
    otra = fa.abrir(ruta)
    try:
        assert [x.total for x in pe.para_calculo(fa.listar(otra, 2026))] == [D("121")]
    finally:
        otra.close()


@pytest.mark.parametrize("accion", [
    lambda c: re_.confirmar(c, 99), lambda c: re_.corregir(c, 99, {"numero": "x"})])
def test_factura_inexistente(con, accion):
    with pytest.raises(KeyError):
        accion(con)
    assert not con.in_transaction
