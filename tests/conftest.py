import pytest

from contabilidad_autonomo import configuracion


@pytest.fixture(autouse=True)
def env_ficticio(tmp_path_factory, monkeypatch):
    """Ninguna prueba lee el ``.env`` real, que puede tener la clave de la IA."""
    ruta = tmp_path_factory.mktemp("config") / ".env"
    monkeypatch.setattr(configuracion, "ruta_env", lambda: ruta)
    for nombre in configuracion.VARIABLES:
        monkeypatch.delenv(nombre, raising=False)
    return ruta
