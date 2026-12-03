"""API HTTP da esteira. Devolve quando o pedido conclui ou espera uma pessoa."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi import HTTPException
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.adk.workflow.utils._workflow_hitl_utils import create_request_input_response
from google.genai import types
from pydantic import BaseModel
from pydantic import Field

from esteira import repositorio
from esteira.fluxo import USUARIO
from esteira.fluxo import criar_aplicacao

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CAMINHO_SESSOES = repositorio.RAIZ / "var" / "sessoes.sqlite"


class CorpoPedido(BaseModel):
    texto: str = Field(min_length=1)


class CorpoResposta(BaseModel):
    pendencia_id: str
    resposta: dict[str, Any]


def _runner() -> Runner:
    return app.state.runner


async def _executar(pedido_id: str, mensagem: types.Content, invocation_id: str | None) -> dict[str, Any]:
    invocacao = invocation_id
    try:
        async for evento in _runner().run_async(
            user_id=USUARIO,
            session_id=pedido_id,
            invocation_id=invocation_id,
            new_message=mensagem,
        ):
            if evento.invocation_id:
                invocacao = evento.invocation_id
    except Exception as erro:
        logger.exception("pedido %s falhou", pedido_id)
        repositorio.falhar(pedido_id, str(erro))
    if invocacao:
        repositorio.definir_invocation(pedido_id, invocacao)
    pedido = repositorio.obter(pedido_id)
    if pedido is None:
        raise HTTPException(status_code=404, detail="pedido não encontrado")
    return repositorio.resposta_publica(pedido)


@asynccontextmanager
async def _vida(aplicacao: FastAPI):
    load_dotenv()
    CAMINHO_SESSOES.parent.mkdir(parents=True, exist_ok=True)
    sessoes = SqliteSessionService(str(CAMINHO_SESSOES))
    aplicacao.state.sessoes = sessoes
    aplicacao.state.runner = Runner(app=criar_aplicacao(), session_service=sessoes, auto_create_session=False)
    yield


app = FastAPI(title="Esteira de acessos da Nimbus", lifespan=_vida)


@app.post("/pedidos", status_code=201)
async def abrir_pedido(corpo: CorpoPedido) -> dict[str, Any]:
    pedido_id = str(uuid.uuid4())
    repositorio.criar_pedido(pedido_id, corpo.texto)
    await app.state.sessoes.create_session(app_name="esteira", user_id=USUARIO, session_id=pedido_id)
    mensagem = types.Content(role="user", parts=[types.Part(text=corpo.texto)])
    return await _executar(pedido_id, mensagem, None)


@app.post("/pedidos/{pedido_id}/respostas")
async def responder(pedido_id: str, corpo: CorpoResposta) -> dict[str, Any]:
    pedido = repositorio.obter(pedido_id)
    if pedido is None:
        raise HTTPException(status_code=404, detail="pedido não encontrado")
    pendencia = pedido["pendencia"]
    if pendencia is None or pendencia.get("id") != corpo.pendencia_id:
        raise HTTPException(status_code=409, detail="não existe pendência com esse id nesse pedido")
    if pendencia["tipo"] == "aprovacao" and "aprovado" not in corpo.resposta:
        raise HTTPException(status_code=422, detail="a resposta de aprovação usa o campo aprovado")
    if pendencia["tipo"] == "dado_faltante" and "texto" not in corpo.resposta:
        raise HTTPException(status_code=422, detail="a resposta ao RH usa o campo texto")
    mensagem = types.Content(
        role="user",
        parts=[create_request_input_response(corpo.pendencia_id, corpo.resposta)],
    )
    return await _executar(pedido_id, mensagem, pedido["invocation_id"])


@app.get("/pedidos/{pedido_id}")
async def consultar(pedido_id: str) -> dict[str, Any]:
    pedido = repositorio.obter(pedido_id)
    if pedido is None:
        raise HTTPException(status_code=404, detail="pedido não encontrado")
    return repositorio.resposta_publica(pedido)


@app.get("/pedidos/{pedido_id}/trilha")
async def consultar_trilha(pedido_id: str) -> list[dict[str, Any]]:
    itens = repositorio.trilha(pedido_id)
    if itens is None:
        raise HTTPException(status_code=404, detail="pedido não encontrado")
    return itens


def main() -> None:
    load_dotenv()
    uvicorn.run("esteira.api:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
