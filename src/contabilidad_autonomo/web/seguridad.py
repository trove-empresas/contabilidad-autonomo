"""Protección de la app local frente a otras webs abiertas en el navegador.

Escuchar solo en ``127.0.0.1`` impide el acceso desde otros equipos, pero no
desde el propio navegador: una web maliciosa puede hacer que su dominio apunte
a ``127.0.0.1`` y leer la respuesta (*DNS rebinding*). Por eso se rechaza toda
petición cuyo ``Host`` no sea el de la app.

Las cabeceras impiden además cargar nada de fuera, incrustar la app en otra
página y que el navegador guarde en disco los datos de las facturas.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware

DIRECCION = "127.0.0.1"
HOSTS_PERMITIDOS = [DIRECCION, "localhost"]

CABECERAS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


def proteger(app: FastAPI) -> None:
    @app.middleware("http")
    async def _cabeceras(request: Request, call_next):
        respuesta = await call_next(request)
        respuesta.headers.update(CABECERAS)
        return respuesta

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS_PERMITIDOS,
                       www_redirect=False)
