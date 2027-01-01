"""Lectura con la IA: el SDK es el real; solo se simula el servidor."""

import base64
import io
import json
import traceback

import httpx2
import pillow_heif
import pytest
from anthropic import DefaultHttpxClient
from PIL import Image

from contabilidad_autonomo import lectura_ia
from contabilidad_autonomo.lectura_ia import ErrorLecturaIA, crear_cliente, leer_documento

CLAVE = "sk-ant-ficticia-123"
ESQUEMA = {"type": "object", "properties": {"total": {"type": "string"}},
           "required": ["total"], "additionalProperties": False}
PDF = b"%PDF-1.4 factura ficticia"
LECTURA = '{"total": "121.00"}'


def _mensaje(*textos, stop="end_turn"):
    return {"id": "msg_1", "type": "message", "role": "assistant",
            "model": lectura_ia.MODELO, "stop_reason": stop, "stop_sequence": None,
            "content": [{"type": "text", "text": t} for t in textos],
            "usage": {"input_tokens": 1, "output_tokens": 1}}


class Servidor:
    def __init__(self, cuerpo=None, estado=200, fallo=None):
        self.cuerpo = cuerpo or _mensaje(LECTURA)
        self.estado, self.fallo, self.peticiones = estado, fallo, []

    def __call__(self, peticion):
        self.peticiones.append(peticion)
        if self.fallo:
            raise self.fallo
        return httpx2.Response(self.estado, json=self.cuerpo)

    def leer(self, contenido=PDF, formato="pdf"):
        cliente = crear_cliente(CLAVE, max_retries=0, http_client=DefaultHttpxClient(
            transport=httpx2.MockTransport(self)))
        return leer_documento(cliente, contenido, formato, ESQUEMA)

    @property
    def enviado(self):
        return json.loads(self.peticiones[0].content)

    @property
    def archivo(self):
        return self.enviado["messages"][0]["content"][0]


def _foto(formato, tamano=(60, 40), **opciones):
    salida = io.BytesIO()
    Image.new("RGB", tamano, "white").save(salida, formato, **opciones)
    return salida.getvalue()


def _abrir_enviada(servidor):
    fuente = servidor.archivo["source"]
    assert (servidor.archivo["type"], fuente["media_type"]) == ("image", "image/jpeg")
    return Image.open(io.BytesIO(base64.b64decode(fuente["data"])))


def test_pdf_se_envia_intacto_con_el_formato_pedido():
    servidor = Servidor()
    assert servidor.leer() == LECTURA
    assert servidor.archivo["type"] == "document"
    assert servidor.archivo["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(servidor.archivo["source"]["data"]) == PDF
    assert servidor.enviado["output_config"]["format"] == {
        "type": "json_schema", "schema": ESQUEMA}
    assert servidor.peticiones[0].headers["authorization"] == f"Bearer {CLAVE}"


@pytest.mark.parametrize("formato", ["jpg", "png", "heic"])
def test_las_fotos_se_envian_como_jpeg(formato):
    pillow_heif.register_heif_opener()
    servidor = Servidor()
    contenido = _foto({"jpg": "JPEG", "png": "PNG", "heic": "HEIF"}[formato], (64, 48))
    assert servidor.leer(contenido, formato) == LECTURA
    assert _abrir_enviada(servidor).size == (64, 48)


def test_foto_girada_se_endereza():
    exif = Image.Exif()
    exif[0x0112] = 6  # orientación: girada 90 grados
    servidor = Servidor()
    servidor.leer(_foto("JPEG", (60, 40), exif=exif), "jpg")
    assert _abrir_enviada(servidor).size == (40, 60)


def test_foto_grande_se_reduce_sin_deformarla():
    servidor = Servidor()
    servidor.leer(_foto("JPEG", (5152, 2576)), "jpg")
    assert _abrir_enviada(servidor).size == (2576, 1288)


def test_lo_transparente_se_envia_blanco():
    salida = io.BytesIO()
    Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(salida, "PNG")
    servidor = Servidor()
    servidor.leer(salida.getvalue(), "png")
    assert _abrir_enviada(servidor).getpixel((10, 10)) == (255, 255, 255)


@pytest.mark.parametrize("contenido", [b"", b"no es una foto", _foto("JPEG")[:200]])
def test_foto_danada_no_se_envia(contenido):
    servidor = Servidor()
    with pytest.raises(ErrorLecturaIA, match="foto"):
        servidor.leer(contenido, "jpg")
    assert not servidor.peticiones


def test_pdf_demasiado_grande_no_se_envia(monkeypatch):
    monkeypatch.setattr(lectura_ia, "_PDF_MAXIMO", 5)
    servidor = Servidor()
    with pytest.raises(ErrorLecturaIA, match="demasiado grande"):
        servidor.leer()
    assert not servidor.peticiones


def test_formato_desconocido():
    with pytest.raises(ValueError, match="gif"):
        Servidor().leer(b"GIF89a", "gif")


@pytest.mark.parametrize("stop, texto", [
    ("max_tokens", "cortada"), ("refusal", "negado"),
    ("schema_enforcement_failed", "válida"), ("motivo_futuro", "válida")])
def test_respuesta_incompleta_se_rechaza_aunque_traiga_texto(stop, texto):
    with pytest.raises(ErrorLecturaIA, match=texto):
        Servidor(_mensaje(LECTURA, stop=stop)).leer()


@pytest.mark.parametrize("textos", [(), ("  ",)])
def test_respuesta_vacia(textos):
    with pytest.raises(ErrorLecturaIA, match="vacío"):
        Servidor(_mensaje(*textos)).leer()


def test_vale_el_ultimo_texto():
    assert Servidor(_mensaje('{"tot', LECTURA)).leer() == LECTURA


@pytest.mark.parametrize("estado, texto", [
    (400, "contraseña"), (401, "clave"), (402, "pago"), (403, "403"),
    (413, "grande"), (429, "límite"), (500, "fallando"), (529, "fallando")])
def test_errores_del_servicio_sin_mostrar_la_clave(estado, texto):
    cuerpo = {"type": "error", "error": {"type": "x", "message": f"fallo con {CLAVE}"}}
    with pytest.raises(ErrorLecturaIA, match=texto) as info:
        Servidor(cuerpo, estado).leer()
    assert CLAVE not in "".join(traceback.format_exception(info.value))


@pytest.mark.parametrize("fallo, texto", [
    (httpx2.ConnectError("sin red"), "conectar"),
    (httpx2.ReadTimeout("lento"), "tardado")])
def test_fallos_de_red(fallo, texto):
    with pytest.raises(ErrorLecturaIA, match=texto):
        Servidor(fallo=fallo).leer()


@pytest.mark.parametrize("clave", ["", "  \n"])
def test_sin_clave(clave, monkeypatch):
    # Aunque haya otra en el sistema: la clave la decide quien llama.
    monkeypatch.setenv("ANTHROPIC_API_KEY", CLAVE)
    with pytest.raises(ErrorLecturaIA, match="Falta la clave"):
        crear_cliente(clave)


@pytest.mark.parametrize("clave", ["sk-ant-ñ123", "sk-ant 123", "sk-ant\n123"])
def test_clave_mal_copiada_no_se_muestra(clave):
    with pytest.raises(ErrorLecturaIA, match="mal copiada") as info:
        crear_cliente(clave)
    assert clave not in str(info.value)
