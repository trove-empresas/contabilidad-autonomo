"""Pruebas de la lectura de ``.env`` (issue #43). Claves inventadas."""

import os
import shutil
import subprocess
import sys
import traceback
from decimal import Decimal as D
from pathlib import Path

import pytest

from contabilidad_autonomo import configuracion as co
from contabilidad_autonomo import pendientes as pe

RAIZ = Path(__file__).resolve().parents[2]
CLAVE = "sk-ant-FICTICIA-no-es-real"


def test_sin_env_se_usan_los_valores_por_defecto(env_ficticio):
    assert not env_ficticio.exists()
    assert co.cargar() == {}
    assert pe.umbral_confianza() == D("0.90")


def test_env_correcto(env_ficticio):
    env_ficticio.write_text(
        f"# comentario\n\nANTHROPIC_API_KEY={CLAVE}\n UMBRAL_CONFIANZA = '0.95' \n",
        encoding="utf-8")
    assert co.cargar() == {"ANTHROPIC_API_KEY": CLAVE, "UMBRAL_CONFIANZA": "0.95"}


def test_el_umbral_del_archivo_se_aplica(env_ficticio):
    env_ficticio.write_text("UMBRAL_CONFIANZA=0.97", encoding="utf-8")
    assert pe.umbral_confianza() == D("0.97")


def test_la_variable_del_sistema_manda(env_ficticio, monkeypatch):
    env_ficticio.write_text("UMBRAL_CONFIANZA=0.97", encoding="utf-8")
    monkeypatch.setenv("UMBRAL_CONFIANZA", "0.80")
    assert pe.umbral_confianza() == D("0.80")


def test_variable_del_sistema_en_blanco_no_tapa_el_archivo(env_ficticio, monkeypatch):
    env_ficticio.write_text("UMBRAL_CONFIANZA=0.97", encoding="utf-8")
    monkeypatch.setenv("UMBRAL_CONFIANZA", " ")
    assert pe.umbral_confianza() == D("0.97")


def test_archivo_guardado_con_windows(env_ficticio):
    env_ficticio.write_bytes(b"\xef\xbb\xbfUMBRAL_CONFIANZA=0.95\r\n# fin\r\n")
    assert co.cargar() == {"UMBRAL_CONFIANZA": "0.95"}


@pytest.mark.parametrize("linea", [
    CLAVE,                                       # solo la clave, sin nombre
    f"{CLAVE}=",                                 # la clave en lugar del nombre
    f"ANTHROPIC_API_KEY: {CLAVE}",
    f"ANTROPIC_API_KEY={CLAVE}",                 # nombre mal escrito
    f"export ANTHROPIC_API_KEY={CLAVE}",
    f"ANTHROPIC_API_KEY={CLAVE} # mi clave",
    f'ANTHROPIC_API_KEY="{CLAVE}',
    f"UMBRAL_CONFIANZA=0.95\nUMBRAL_CONFIANZA={CLAVE}",
])
def test_linea_mal_escrita_dice_el_numero_y_no_el_contenido(env_ficticio, linea):
    env_ficticio.write_text(f"# comentario\n{linea}\n", encoding="utf-8")
    with pytest.raises(co.ErrorConfiguracion) as e:
        co.cargar()
    assert f"línea {3 if chr(10) in linea else 2} " in str(e.value)
    assert CLAVE not in "".join(traceback.format_exception(e.value))


def test_archivo_en_otra_codificacion_no_muestra_el_contenido(env_ficticio):
    env_ficticio.write_bytes(f"ANTHROPIC_API_KEY={CLAVE}".encode("utf-16"))
    with pytest.raises(co.ErrorConfiguracion, match="UTF-8") as e:
        co.cargar()
    assert "sk-ant" not in "".join(traceback.format_exception(e.value))


def test_env_que_no_es_un_archivo_es_error(env_ficticio):
    env_ficticio.mkdir()
    with pytest.raises(co.ErrorConfiguracion):
        co.cargar()


@pytest.mark.parametrize("valor", [CLAVE, "7.5123", "-0.9876"])
def test_umbral_invalido_no_muestra_el_valor(env_ficticio, valor):
    """La clave pegada por error en la línea del umbral no debe verse."""
    env_ficticio.write_text(f"UMBRAL_CONFIANZA={valor}", encoding="utf-8")
    with pytest.raises(ValueError) as e:
        pe.umbral_confianza()
    assert valor not in "".join(traceback.format_exception(e.value))


def test_no_se_copia_nada_al_entorno_del_sistema(env_ficticio):
    env_ficticio.write_text(f"ANTHROPIC_API_KEY={CLAVE}", encoding="utf-8")
    co.cargar()
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_la_plantilla_env_example_se_lee_sin_errores():
    assert co.leer_env(RAIZ / ".env.example") == {
        "ANTHROPIC_API_KEY": "", "UMBRAL_CONFIANZA": "0.90"}


def test_encuentra_el_env_del_proyecto_desde_otra_carpeta(tmp_path):
    """En un proyecto de mentira, arrancando Python desde otra carpeta."""
    proyecto, otra = tmp_path / "proyecto", tmp_path / "otra"
    shutil.copytree(RAIZ / "src", proyecto / "src")
    (proyecto / "pyproject.toml").touch()
    (proyecto / ".env").write_text("UMBRAL_CONFIANZA=0.93", encoding="utf-8")
    otra.mkdir()
    r = subprocess.run(
        [sys.executable, "-c", "from contabilidad_autonomo.pendientes import "
         "umbral_confianza; print(umbral_confianza())"],
        cwd=otra, env={**os.environ, "PYTHONPATH": str(proyecto / "src")},
        capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "0.93"
