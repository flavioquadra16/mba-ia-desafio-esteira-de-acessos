"""Grafo da esteira: leitura do pedido, política em código, ramos paralelos e pausa humana."""

from __future__ import annotations

import os
import uuid
from typing import Any, Literal

import httpx
from google.adk.agents.llm_agent import Agent
from google.adk.apps.app import App
from google.adk.apps.app import ResumabilityConfig
from google.adk.events.request_input import RequestInput
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from google.adk.workflow import FunctionNode
from google.adk.workflow import JoinNode
from google.adk.workflow import START
from google.adk.workflow import Workflow
from google.genai import types
from pydantic import BaseModel
from pydantic import Field

from esteira import provisionar
from esteira import repositorio
from esteira.diretorio import url_diretorio
from esteira.plugin import TrilhaPlugin
from esteira.politica import calcular_acessos
from esteira.politica import carregar_politica
from esteira.politica import recursos_da_politica
from esteira.politica import separar_sensiveis
from esteira.resolver import resolver

USUARIO = "rh"


class PedidoExtraido(BaseModel):
    tipo: Literal["admissao", "desligamento"] | None = Field(
        default=None, description="admissao ou desligamento, se o texto deixar claro"
    )
    nome: str | None = Field(default=None, description="Nome da pessoa como aparece no pedido")
    time: str | None = Field(default=None, description="Id do time confirmado em consultar_time, ou null")
    cargo: str | None = Field(default=None, description="Id do cargo confirmado em listar_cargos, ou null")
    nivel: Literal["junior", "pleno", "senior"] | None = None
    email: str | None = Field(default=None, description="E-mail citado no pedido, se houver")


def _pid(ctx: Any) -> str:
    return ctx.session.id


def _pedido_publico(pedido: dict[str, Any]) -> dict[str, Any]:
    return {
        "tipo": pedido["tipo"],
        "pessoa": pedido["pessoa"],
        "time": pedido["time"],
        "cargo": pedido["cargo"],
        "nivel": pedido["nivel"],
    }


def _modelo() -> str:
    return os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")


def criar_aplicacao() -> App:
    interpretar = Agent(
        name="interpretar_pedido",
        model=_modelo(),
        instruction=(
            "Você lê um pedido de RH da Nimbus e devolve somente o JSON do esquema. "
            "Consulte o diretório pelas ferramentas MCP antes de preencher time, cargo, nível ou e-mail. "
            "listar_times e consultar_time confirmam o time. listar_cargos confirma cargo e nível. "
            "consultar_colaborador confirma quem será desligado. "
            "Use o id canônico quando a ferramenta confirmar. "
            "Se o texto não trouxer o dado, ou se a ferramenta não encontrar, deixe o campo null. "
            "Não invente time, cargo, nível ou pessoa. Não escolha acessos, canais nem papéis."
        ),
        tools=[
            McpToolset(
                connection_params=StreamableHTTPConnectionParams(url=url_diretorio()),
            )
        ],
        output_schema=PedidoExtraido,
        generate_content_config=types.GenerateContentConfig(temperature=0),
    )

    async def conferir(ctx: Any, node_input: Any) -> dict[str, Any]:
        pedido_id = _pid(ctx)
        proposta = node_input if isinstance(node_input, dict) else {}
        repositorio.registrar(pedido_id, "pedido_extraido", proposta)
        texto = repositorio.obter(pedido_id)["texto"]
        resultado = await resolver(texto, proposta)
        if not resultado["completo"]:
            pendencia = {"id": str(uuid.uuid4()), "tipo": "dado_faltante", "mensagem": resultado["mensagem"]}
            repositorio.definir_pendencia(pedido_id, pendencia)
            repositorio.registrar(pedido_id, "pergunta_rh", pendencia)
            ctx.route = "perguntar"
            return {"pendencia_id": pendencia["id"]}

        bruto = resultado["pedido"]
        publico = _pedido_publico(bruto)
        if bruto["tipo"] == "admissao":
            politica = carregar_politica()
            acessos = calcular_acessos(politica, bruto["time"], bruto["nivel"])
            plano = {"pedido": bruto, "acessos": acessos, "partes": separar_sensiveis(politica, acessos)}
            repositorio.guardar_pedido(pedido_id, publico, plano)
            repositorio.registrar(pedido_id, "pedido_estruturado", {"pedido": publico, "acessos": acessos})
            ctx.route = "admissao"
            return plano

        plano = {"pedido": bruto, "revogacao": recursos_da_politica(carregar_politica())}
        repositorio.guardar_pedido(pedido_id, publico, plano)
        repositorio.registrar(pedido_id, "pedido_estruturado", {"pedido": publico})
        ctx.route = "desligamento"
        return plano

    async def perguntar(ctx: Any):
        pedido_id = _pid(ctx)
        pendencia = repositorio.obter(pedido_id)["pendencia"]
        resposta = ctx.resume_inputs.get(pendencia["id"]) if pendencia else None
        if not isinstance(resposta, dict):
            yield RequestInput(
                interrupt_id=pendencia["id"],
                message=pendencia["mensagem"],
                payload=pendencia,
            )
            return
        texto = resposta.get("texto") or ""
        repositorio.registrar(pedido_id, "resposta_rh", {"pendencia_id": pendencia["id"], "resposta": resposta})
        acumulado = repositorio.anexar_texto(pedido_id, str(texto))
        repositorio.limpar_pendencia(pedido_id)
        ctx.route = "seguir"
        yield acumulado

    async def provisionar_email(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        if plano["partes"]["livres"]["email"]:
            async with httpx.AsyncClient() as client:
                await provisionar.garantir_email(client, pedido_id, plano["pedido"]["email"])
        return {"sistema": "email"}

    async def provisionar_github(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        async with httpx.AsyncClient() as client:
            for time in plano["partes"]["livres"]["times_github"]:
                await provisionar.garantir_github(client, pedido_id, plano["pedido"]["email"], time)
        return {"sistema": "github"}

    async def provisionar_chat(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        async with httpx.AsyncClient() as client:
            for canal in plano["partes"]["livres"]["canais"]:
                await provisionar.garantir_chat(client, pedido_id, plano["pedido"]["email"], canal)
        return {"sistema": "chat"}

    async def provisionar_nuvem(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        async with httpx.AsyncClient() as client:
            for papel in plano["partes"]["livres"]["papeis_nuvem"]:
                await provisionar.garantir_papel(client, pedido_id, plano["pedido"]["email"], papel)
        return {"sistema": "nuvem"}

    async def decidir_sensiveis(ctx: Any):
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        sensiveis = plano["partes"]["sensiveis"]
        itens = [f"github:{time}" for time in sensiveis["times_github"]]
        itens += [f"chat:{canal}" for canal in sensiveis["canais"]]
        itens += [f"nuvem:{papel}" for papel in sensiveis["papeis_nuvem"]]
        if not itens:
            decisao = {"necessaria": False, "aprovado": None}
            repositorio.guardar_decisao(pedido_id, decisao)
            yield decisao
            return

        atual = repositorio.obter(pedido_id)
        pendencia = atual["pendencia"]
        if pendencia is None or pendencia.get("tipo") != "aprovacao":
            gestor = plano["pedido"]["gestor"]
            pendencia = {
                "id": str(uuid.uuid4()),
                "tipo": "aprovacao",
                "mensagem": f"{gestor['nome']} precisa aprovar os acessos sensíveis.",
                "gestor": gestor,
                "acessos_sensiveis": itens,
            }
            repositorio.definir_pendencia(pedido_id, pendencia)
            repositorio.registrar(pedido_id, "aprovacao_solicitada", pendencia)

        resposta = ctx.resume_inputs.get(pendencia["id"])
        if not isinstance(resposta, dict) or "aprovado" not in resposta:
            yield RequestInput(interrupt_id=pendencia["id"], message=pendencia["mensagem"], payload=pendencia)
            return

        decisao = {
            "necessaria": True,
            "aprovado": bool(resposta["aprovado"]),
            "gestor": pendencia["gestor"],
            "acessos_sensiveis": itens,
        }
        repositorio.guardar_decisao(pedido_id, decisao)
        repositorio.registrar(pedido_id, "decisao_gestor", decisao)
        repositorio.limpar_pendencia(pedido_id)
        yield decisao

    async def sensivel_github(ctx: Any) -> dict[str, Any]:
        pedido_id = _pid(ctx)
        dados = repositorio.obter(pedido_id)
        if not (dados["decisao"] or {}).get("aprovado"):
            return {"pulado": True}
        plano = dados["plano"]
        async with httpx.AsyncClient() as client:
            for time in plano["partes"]["sensiveis"]["times_github"]:
                await provisionar.garantir_github(client, pedido_id, plano["pedido"]["email"], time)
        return {"sistema": "github"}

    async def sensivel_chat(ctx: Any) -> dict[str, Any]:
        pedido_id = _pid(ctx)
        dados = repositorio.obter(pedido_id)
        if not (dados["decisao"] or {}).get("aprovado"):
            return {"pulado": True}
        plano = dados["plano"]
        async with httpx.AsyncClient() as client:
            for canal in plano["partes"]["sensiveis"]["canais"]:
                await provisionar.garantir_chat(client, pedido_id, plano["pedido"]["email"], canal)
        return {"sistema": "chat"}

    async def sensivel_nuvem(ctx: Any) -> dict[str, Any]:
        pedido_id = _pid(ctx)
        dados = repositorio.obter(pedido_id)
        if not (dados["decisao"] or {}).get("aprovado"):
            return {"pulado": True}
        plano = dados["plano"]
        async with httpx.AsyncClient() as client:
            for papel in plano["partes"]["sensiveis"]["papeis_nuvem"]:
                await provisionar.garantir_papel(client, pedido_id, plano["pedido"]["email"], papel)
        return {"sistema": "nuvem"}

    async def revogar_email(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        async with httpx.AsyncClient() as client:
            await provisionar.revogar_email(client, pedido_id, plano["pedido"]["email"])
        return {"sistema": "email"}

    async def revogar_github(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        async with httpx.AsyncClient() as client:
            for time in plano["revogacao"]["times_github"]:
                await provisionar.revogar_github(client, pedido_id, plano["pedido"]["email"], time)
        return {"sistema": "github"}

    async def revogar_chat(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        plano = repositorio.obter(pedido_id)["plano"]
        async with httpx.AsyncClient() as client:
            for canal in plano["revogacao"]["canais"]:
                await provisionar.revogar_chat(client, pedido_id, plano["pedido"]["email"], canal)
        return {"sistema": "chat"}

    async def revogar_nuvem(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        email = repositorio.obter(pedido_id)["plano"]["pedido"]["email"]
        async with httpx.AsyncClient() as client:
            await provisionar.revogar_papeis(client, pedido_id, email)
        return {"sistema": "nuvem"}

    async def concluir(ctx: Any) -> dict[str, str]:
        pedido_id = _pid(ctx)
        repositorio.concluir(pedido_id)
        repositorio.registrar(pedido_id, "concluido", repositorio.resposta_publica(repositorio.obter(pedido_id)))
        return {"situacao": "concluido"}

    nos = {
        "conferir": FunctionNode(func=conferir, name="conferir"),
        "perguntar": FunctionNode(func=perguntar, name="perguntar", rerun_on_resume=True),
        "email": FunctionNode(func=provisionar_email, name="provisionar_email"),
        "github": FunctionNode(func=provisionar_github, name="provisionar_github"),
        "chat": FunctionNode(func=provisionar_chat, name="provisionar_chat"),
        "nuvem": FunctionNode(func=provisionar_nuvem, name="provisionar_nuvem"),
        "decidir": FunctionNode(func=decidir_sensiveis, name="decidir_sensiveis", rerun_on_resume=True),
        "juntar_livres": JoinNode(name="juntar_livres"),
        "sens_github": FunctionNode(func=sensivel_github, name="sensivel_github"),
        "sens_chat": FunctionNode(func=sensivel_chat, name="sensivel_chat"),
        "sens_nuvem": FunctionNode(func=sensivel_nuvem, name="sensivel_nuvem"),
        "juntar_sensiveis": JoinNode(name="juntar_sensiveis"),
        "revogar_email": FunctionNode(func=revogar_email, name="revogar_email"),
        "revogar_github": FunctionNode(func=revogar_github, name="revogar_github"),
        "revogar_chat": FunctionNode(func=revogar_chat, name="revogar_chat"),
        "revogar_nuvem": FunctionNode(func=revogar_nuvem, name="revogar_nuvem"),
        "juntar_desligamento": JoinNode(name="juntar_desligamento"),
        "concluir": FunctionNode(func=concluir, name="concluir"),
    }

    fluxo = Workflow(
        name="esteira_de_acessos",
        edges=[
            (START, interpretar),
            (interpretar, nos["conferir"]),
            (nos["conferir"], {"perguntar": nos["perguntar"], "admissao": (
                nos["email"], nos["github"], nos["chat"], nos["nuvem"], nos["decidir"]
            ), "desligamento": (
                nos["revogar_email"], nos["revogar_github"], nos["revogar_chat"], nos["revogar_nuvem"]
            )}),
            (nos["perguntar"], interpretar),
            (nos["email"], nos["juntar_livres"]),
            (nos["github"], nos["juntar_livres"]),
            (nos["chat"], nos["juntar_livres"]),
            (nos["nuvem"], nos["juntar_livres"]),
            (nos["decidir"], nos["juntar_livres"]),
            (nos["juntar_livres"], nos["sens_github"]),
            (nos["juntar_livres"], nos["sens_chat"]),
            (nos["juntar_livres"], nos["sens_nuvem"]),
            (nos["sens_github"], nos["juntar_sensiveis"]),
            (nos["sens_chat"], nos["juntar_sensiveis"]),
            (nos["sens_nuvem"], nos["juntar_sensiveis"]),
            (nos["juntar_sensiveis"], nos["concluir"]),
            (nos["revogar_email"], nos["juntar_desligamento"]),
            (nos["revogar_github"], nos["juntar_desligamento"]),
            (nos["revogar_chat"], nos["juntar_desligamento"]),
            (nos["revogar_nuvem"], nos["juntar_desligamento"]),
            (nos["juntar_desligamento"], nos["concluir"]),
        ],
    )
    return App(
        name="esteira",
        root_agent=fluxo,
        plugins=[TrilhaPlugin()],
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
