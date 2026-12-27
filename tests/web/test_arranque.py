"""Pruebas del arranque: copia de seguridad, puerto y carpeta de datos."""

import sqlite3
from contextlib import closing

import pytest

from contabilidad_autonomo import __main__ as arranque
from contabilidad_autonomo import copias
from contabilidad_autonomo import facturas as fa


def _copias(datos):
    return sorted((datos / "copias").glob("*.sqlite3"))


def _version(base):
    with closing(sqlite3.connect(base)) as con:
        return con.execute("PRAGMA user_version").fetchone()[0]


def test_primer_arranque_crea_la_base_sin_copia(tmp_path):
    base = arranque.preparar_base(tmp_path / "datos")
    assert _version(base) == fa.VERSION_ESQUEMA
    assert _copias(tmp_path / "datos") == []


def test_copia_una_vez_al_dia(tmp_path):
    arranque.preparar_base(tmp_path)
    arranque.preparar_base(tmp_path)
    arranque.preparar_base(tmp_path)
    assert len(_copias(tmp_path)) == 1


def test_antes_de_actualizar_el_esquema_copia_aunque_ya_haya_copia_de_hoy(
        tmp_path, monkeypatch):
    base = arranque.preparar_base(tmp_path)
    (tmp_path / "copias").mkdir()
    # Marca de «ya hay copia de hoy»: por sí sola, evitaría la copia.
    copias.copia_al_arrancar(base, tmp_path / "copias")
    for c in _copias(tmp_path):
        c.rename(c.with_name("anterior.sqlite3"))
    monkeypatch.setattr(fa, "_MIGRACIONES",
                        [*fa._MIGRACIONES, "CREATE TABLE nueva (id INTEGER);"])
    nueva = fa.VERSION_ESQUEMA + 1
    monkeypatch.setattr(fa, "VERSION_ESQUEMA", nueva)

    arranque.preparar_base(tmp_path)

    assert _version(base) == nueva
    copia, = [c for c in _copias(tmp_path) if c.name != "anterior.sqlite3"]
    assert _version(copia) == nueva - 1


def test_base_de_una_version_mas_nueva_da_un_mensaje_claro(tmp_path, capsys):
    base = arranque.preparar_base(tmp_path)
    with closing(sqlite3.connect(base)) as con:
        con.execute("PRAGMA user_version = 999")
    assert arranque.main(["--datos", str(tmp_path), "--puerto", "0"]) == 1
    assert "versión más nueva" in capsys.readouterr().err
    assert _version(base) == 999


def test_solo_escucha_en_este_equipo():
    with closing(arranque.reservar_puerto(0)) as s:
        assert s.getsockname()[0] == "127.0.0.1"


def test_puerto_ocupado_avisa_y_no_toca_los_datos(tmp_path, capsys):
    with closing(arranque.reservar_puerto(0)) as s:
        puerto = s.getsockname()[1]
        datos = tmp_path / "datos"
        assert arranque.main(["--datos", str(datos), "--puerto", str(puerto)]) == 1
    assert "ya está abierta" in capsys.readouterr().err
    assert not datos.exists()


def test_los_datos_van_a_la_carpeta_del_proyecto(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    raiz = arranque.Path(__file__).resolve().parents[2]
    assert arranque.carpeta_por_defecto() == raiz / "datos"


def test_fuera_del_proyecto_exige_indicar_la_carpeta(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(arranque, "_RAIZ", tmp_path)
    with pytest.raises(SystemExit):
        arranque.main([])
    assert "--datos" in capsys.readouterr().err
