"""Pruebas de la conversión de la respuesta de la IA (issue #33). Datos inventados."""

import json
from datetime import date
from decimal import Decimal

import pytest

from contabilidad_autonomo import facturas
from contabilidad_autonomo.extraccion import ESQUEMA, RespuestaInvalida, interpretar
from contabilidad_autonomo.facturas import PENDIENTE, LineaIva
from contabilidad_autonomo.pendientes import motivos_pendiente


def campo(valor, confianza=0.99):
    return {"valor": valor, "confianza": confianza}


def linea(base="100.00", tipo="21", cuota="21.00", confianza=0.99):
    return {"base": campo(base, confianza), "tipo_iva": campo(tipo, confianza),
            "cuota": campo(cuota, confianza)}


def respuesta(**cambios):
    datos = {
        "emisor_nombre": campo("Papelería Ficticia SL"),
        "emisor_nif": campo("B12345674"),
        "receptor_nombre": campo("Ana Inventada"),
        "receptor_nif": campo("12345678Z"),
        "fecha": campo("2026-03-15"),
        "numero": campo("F-2026/001"),
        "moneda": campo("EUR"),
        "retencion_irpf": campo("0.00"),
        "total": campo("121.00"),
        "concepto": campo("Material de oficina"),
        "lineas": [linea()],
    }
    datos.update(cambios)
    return datos


def leer(datos, tipo="recibida", **kw):
    return interpretar(json.dumps(datos), tipo, **kw)


def campos_no_leidos(extraccion):
    return [n.campo for n in extraccion.no_leidos]


def test_respuesta_correcta():
    e = leer(respuesta(), ruta_archivo="originales/x.pdf")
    f = e.factura
    assert e.no_leidos == ()
    assert (f.tipo, f.emisor_nombre, f.emisor_nif) == (
        "recibida", "Papelería Ficticia SL", "B12345674")
    assert (f.receptor_nombre, f.receptor_nif) == ("Ana Inventada", "12345678Z")
    assert (f.fecha, f.numero) == (date(2026, 3, 15), "F-2026/001")
    assert f.lineas == (LineaIva(Decimal("100.00"), Decimal("21"), Decimal("21.00")),)
    assert (f.total, f.retencion_irpf) == (Decimal("121.00"), Decimal("0.00"))
    assert (f.concepto, f.ruta_archivo) == ("Material de oficina", "originales/x.pdf")
    importes = [f.total, f.retencion_irpf, f.confianza_extraccion,
                f.lineas[0].base, f.lineas[0].tipo_iva, f.lineas[0].cuota]
    assert all(type(x) is Decimal for x in importes)


def test_nace_pendiente_y_sin_clasificar_aunque_la_confianza_sea_total():
    datos = respuesta(lineas=[linea(confianza=1)])
    for nombre, c in datos.items():
        if nombre != "lineas":
            c["confianza"] = 1
    f = leer(datos).factura
    assert f.confianza_extraccion == 1
    assert f.estado == PENDIENTE
    assert f.clasificacion_iva is None
    assert motivos_pendiente(f) == ["falta: clasificación de IVA"]


def test_se_guarda_y_se_lee_igual_de_la_base():
    con = facturas.abrir(":memory:")
    guardada = facturas.crear(con, leer(respuesta()).factura)
    assert facturas.leer(con, guardada.id) == guardada


@pytest.mark.parametrize("nombre", [
    "emisor_nif", "receptor_nif", "fecha", "numero", "moneda", "retencion_irpf", "total"])
def test_confianza_es_la_mas_baja_de_los_campos_clave(nombre):
    datos = respuesta()
    datos[nombre]["confianza"] = 0.42
    assert leer(datos).factura.confianza_extraccion == Decimal("0.42")


@pytest.mark.parametrize("nombre", ["base", "tipo_iva", "cuota"])
def test_la_confianza_cuenta_todas_las_lineas(nombre):
    segunda = linea("10.00", "10", "1.00")
    segunda[nombre]["confianza"] = 0.3
    f = leer(respuesta(lineas=[linea(), segunda], total=campo("132.00"))).factura
    assert f.confianza_extraccion == Decimal("0.3")


@pytest.mark.parametrize("nombre", ["emisor_nombre", "receptor_nombre", "concepto"])
def test_nombres_y_concepto_no_bajan_la_confianza_pero_se_avisa(nombre):
    e = leer(respuesta(**{nombre: campo(None, 0)}))
    assert e.factura.confianza_extraccion == Decimal("0.99")
    assert campos_no_leidos(e) == [nombre]


@pytest.mark.parametrize("nombre", ["emisor_nif", "receptor_nif", "numero"])
@pytest.mark.parametrize("vacio", [None, "", "  "])
def test_nif_o_numero_ausente_queda_vacio_y_confianza_cero(nombre, vacio):
    # Aunque la IA diga estar segura de que no aparece.
    e = leer(respuesta(**{nombre: campo(vacio, 1)}))
    assert getattr(e.factura, nombre) == ""
    assert e.factura.confianza_extraccion == 0
    assert campos_no_leidos(e) == [nombre]
    assert any(m.startswith("falta: ") for m in motivos_pendiente(e.factura))


@pytest.mark.parametrize("nombre", ["fecha", "moneda", "retencion_irpf", "total"])
def test_sin_un_dato_imprescindible_no_hay_factura_pero_se_conserva_el_resto(nombre):
    e = leer(respuesta(**{nombre: campo(None, 0)}))
    assert e.factura is None
    assert campos_no_leidos(e) == [nombre]
    assert e.leidos[nombre] is None
    assert e.leidos["numero"] == "F-2026/001"
    assert e.leidos["lineas"][0]["base"] == Decimal("100.00")


@pytest.mark.parametrize("nombre", ["base", "tipo_iva", "cuota"])
def test_linea_incompleta_no_se_descarta_ni_se_calcula(nombre):
    rota = linea()
    rota[nombre] = campo(None, 0)
    e = leer(respuesta(lineas=[linea(), rota]))
    assert e.factura is None
    assert campos_no_leidos(e) == [f"lineas[1].{nombre}"]
    assert len(e.leidos["lineas"]) == 2


def test_sin_desglose_de_iva_queda_pendiente():
    e = leer(respuesta(lineas=[]))
    assert e.factura.lineas == ()
    assert e.factura.confianza_extraccion == 0
    assert campos_no_leidos(e) == ["lineas"]
    assert any("desglose de IVA" in m for m in motivos_pendiente(e.factura))


@pytest.mark.parametrize("texto", [
    "121,00", "1.234,56", "1,234.56", "121.005", "121 €", "1e3", "NaN", "Infinity",
    "١٢١", "9" * 13, "+121.00", "121."])
def test_importe_mal_formado_no_se_interpreta(texto):
    e = leer(respuesta(total=campo(texto)))
    assert e.factura is None
    assert campos_no_leidos(e) == ["total"]
    assert e.no_leidos[0].motivo == f"importe no reconocido: {texto!r}"


@pytest.mark.parametrize("texto", ["2026-02-30", "15/03/2026", "20260315", "2026-W11-7"])
def test_fecha_mal_formada_no_se_interpreta(texto):
    e = leer(respuesta(fecha=campo(texto)))
    assert e.factura is None
    assert campos_no_leidos(e) == ["fecha"]


@pytest.mark.parametrize("texto", ["21 %", "-21", "101", "21,0"])
def test_porcentaje_mal_formado_no_se_interpreta(texto):
    e = leer(respuesta(lineas=[linea(tipo=texto)]))
    assert e.factura is None
    assert campos_no_leidos(e) == ["lineas[0].tipo_iva"]


def test_retencion_negativa_no_se_interpreta():
    e = leer(respuesta(retencion_irpf=campo("-15.00"), total=campo("106.00")))
    assert e.factura is None
    assert campos_no_leidos(e) == ["retencion_irpf"]


def test_factura_rectificativa_con_importes_negativos():
    f = leer(respuesta(lineas=[linea("-100.00", "21", "-21.00")],
                       total=campo("-121.00"))).factura
    assert f.total == Decimal("-121.00")
    assert not any("cuadran" in m for m in motivos_pendiente(f))


def test_otra_moneda_no_se_toma_como_euros():
    e = leer(respuesta(moneda=campo("USD")))
    assert e.factura is None
    assert e.leidos["total"] == Decimal("121.00")
    assert "USD" in e.no_leidos[0].motivo


def test_varios_tipos_de_iva():
    f = leer(respuesta(
        lineas=[linea(), linea("50.00", "10", "5.00"), linea("20.00", "4", "0.80")],
        retencion_irpf=campo("15.00"), total=campo("181.80")), tipo="emitida").factura
    assert [l.tipo_iva for l in f.lineas] == [Decimal(21), Decimal(10), Decimal(4)]
    assert f.retencion_irpf == Decimal("15.00")
    assert motivos_pendiente(f) == ["falta: clasificación de IVA"]


def test_no_corrige_importes_que_no_cuadran():
    f = leer(respuesta(total=campo("999.00"))).factura
    assert f.total == Decimal("999.00")
    assert any("no cuadran" in m for m in motivos_pendiente(f))


@pytest.mark.parametrize("confianza", [-0.01, 1.01, 95, "0.9", None, True])
def test_confianza_no_valida_rechaza_la_respuesta(confianza):
    with pytest.raises(RespuestaInvalida, match="total: la confianza"):
        leer(respuesta(total=campo("121.00", confianza)))


@pytest.mark.parametrize("texto", [
    "", "no es json", '{"total": ', "```json\n{}\n```", "[" * 100_000,
    '{"total": NaN}', '{"total": 1, "total": 2}', "[]", "null", "{}"])
def test_json_no_valido_rechaza_la_respuesta(texto):
    with pytest.raises(RespuestaInvalida):
        interpretar(texto, "recibida")


@pytest.mark.parametrize("cambios", [
    {"campo_inventado": campo("x")},
    {"lineas": None},
    {"lineas": ["x"]},
    {"lineas": [{"base": campo("1.00")}]},
    {"total": "121.00"},
    {"total": {"valor": "121.00"}},
    {"total": campo(121.0)},  # los importes llegan como texto, no como número
])
def test_formato_distinto_del_pedido_rechaza_la_respuesta(cambios):
    with pytest.raises(RespuestaInvalida):
        leer(respuesta(**cambios))


@pytest.mark.parametrize("nombre", list(ESQUEMA["properties"]))
def test_el_esquema_exige_todos_los_campos(nombre):
    assert nombre in ESQUEMA["required"]
    datos = respuesta()
    del datos[nombre]
    with pytest.raises(RespuestaInvalida, match=nombre):
        leer(datos)


def test_tipo_de_factura_desconocido():
    with pytest.raises(ValueError, match="Tipo de factura"):
        leer(respuesta(), tipo="otra")
