"""Páginas de la app. Solo lee de la base y muestra: aquí no se suma nada."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from contabilidad_autonomo import facturas as fa
from contabilidad_autonomo.web.seguridad import proteger

_AQUI = Path(__file__).parent


def euros(importe: Decimal) -> str:
    """``Decimal("-1234.5")`` -> ``-1.234,50 €``."""
    texto = f"{importe:,.2f}"
    return texto.translate(str.maketrans(",.", ".,")) + " €"


def fecha_es(fecha: date) -> str:
    return f"{fecha:%d/%m/%Y}"


def contraparte(f: fa.Factura) -> str:
    """El cliente en una factura emitida; el proveedor en una recibida."""
    return f.receptor_nombre if f.tipo == fa.EMITIDA else f.emisor_nombre


def crear_app(base: Path) -> FastAPI:
    """Crea la app sobre la base de datos ``base``."""
    # Sin /docs ni /openapi.json: no hacen falta y cargan archivos de fuera.
    app = FastAPI(title="Contabilidad", docs_url=None, redoc_url=None,
                  openapi_url=None)
    proteger(app)
    app.mount("/estaticos", StaticFiles(directory=_AQUI / "estaticos"),
              name="estaticos")
    plantillas = Jinja2Templates(directory=_AQUI / "plantillas")
    plantillas.env.filters.update(
        euros=euros, fecha_es=fecha_es, contraparte=contraparte)

    @app.get("/", response_class=HTMLResponse)
    def lista(request: Request,
              anio: Annotated[int | None, Query(ge=1900, le=2999)] = None):
        with closing(fa.abrir(base)) as con:
            anios = fa.anios_con_facturas(con)
            if anio is None:
                anio = anios[0] if anios else date.today().year
            facturas = fa.listar(con, anio)
        return plantillas.TemplateResponse(request, "lista.html", {
            "anio": anio, "anios": anios, "facturas": facturas})

    return app
