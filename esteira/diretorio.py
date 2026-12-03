"""Consultas ao diretório exclusivamente pelo servidor MCP."""

from __future__ import annotations

import json
import os
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL_PADRAO = "http://localhost:8765/mcp"


def url_diretorio() -> str:
    return os.environ.get("NIMBUS_DIRETORIO_MCP_URL", URL_PADRAO)


async def chamar(ferramenta: str, argumentos: dict[str, Any] | None = None) -> dict[str, Any]:
    async with streamablehttp_client(url_diretorio()) as (leitura, escrita, _):
        async with ClientSession(leitura, escrita) as sessao:
            await sessao.initialize()
            resultado = await sessao.call_tool(ferramenta, argumentos or {})
    if resultado.isError:
        raise RuntimeError(f"MCP {ferramenta} falhou: {resultado.content}")
    estruturado = getattr(resultado, "structuredContent", None)
    if isinstance(estruturado, dict):
        return estruturado
    textos = [bloco.text for bloco in resultado.content if getattr(bloco, "text", None)]
    if not textos:
        return {}
    return json.loads("".join(textos))
