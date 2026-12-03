"""Escritas idempotentes nos quatro sistemas. Efeito duplicado não é aceito."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from esteira import repositorio
from esteira.politica import descrever_acesso

logger = logging.getLogger(__name__)

URL_PADRAO = "http://localhost:8100"
TENTATIVAS = 12


def url_sistemas() -> str:
    return os.environ.get("NIMBUS_SISTEMAS_URL", URL_PADRAO).rstrip("/")


def _efeito(resposta: httpx.Response) -> str:
    if resposta.status_code in (503, 504):
        return "erro_transiente"
    try:
        corpo = resposta.json()
    except ValueError:
        corpo = None
    if isinstance(corpo, dict) and corpo.get("ja_era_membro") is True:
        return "ja_existia"
    if resposta.status_code == 409:
        return "ja_existia"
    if resposta.status_code in (200, 201):
        return "criado"
    if resposta.status_code == 204:
        return "removido_ou_ausente"
    if resposta.status_code == 404:
        return "nao_encontrado"
    return f"http_{resposta.status_code}"


async def _chamar(
    client: httpx.AsyncClient,
    pedido_id: str,
    sistema: str,
    operacao: str,
    alvo: str,
    metodo: str,
    caminho: str,
    *,
    json: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response | None:
    """Uma tentativa. 503 e 504 voltam para o chamador decidir se repete."""
    try:
        resposta = await client.request(metodo, f"{url_sistemas()}{caminho}", json=json, headers=headers, timeout=30)
    except httpx.HTTPError as erro:
        repositorio.registrar(
            pedido_id,
            "chamada_sistema",
            {"sistema": sistema, "operacao": operacao, "alvo": alvo, "resultado": str(erro)},
        )
        logger.warning("falha de rede em %s %s: %s", sistema, alvo, erro)
        return None
    repositorio.registrar(
        pedido_id,
        "chamada_sistema",
        {
            "sistema": sistema,
            "operacao": operacao,
            "alvo": alvo,
            "status": resposta.status_code,
            "resultado": _efeito(resposta),
        },
    )
    return resposta


def _transiente(resposta: httpx.Response | None) -> bool:
    return resposta is None or resposta.status_code in (503, 504)


async def listar_chat(client: httpx.AsyncClient, pedido_id: str, canal: str) -> list[dict[str, Any]]:
    resposta = await _chamar(client, pedido_id, "chat", "listar_membros", canal, "GET", f"/chat/canais/{canal}/membros")
    if resposta is None or resposta.status_code != 200:
        raise RuntimeError(f"não foi possível listar o canal {canal}")
    return resposta.json().get("registros", [])


async def listar_papeis(client: httpx.AsyncClient, pedido_id: str, email: str) -> list[dict[str, Any]]:
    resposta = await _chamar(
        client,
        pedido_id,
        "nuvem",
        "listar_atribuicoes",
        email,
        "GET",
        f"/nuvem/papeis?email={email}",
    )
    if resposta is None or resposta.status_code != 200:
        raise RuntimeError(f"não foi possível listar os papéis de {email}")
    return resposta.json().get("atribuicoes", [])


async def garantir_email(client: httpx.AsyncClient, pedido_id: str, email: str) -> None:
    for _ in range(TENTATIVAS):
        resposta = await _chamar(
            client, pedido_id, "email", "criar_conta", email, "POST", "/email/contas", json={"email": email}
        )
        if resposta is not None and resposta.status_code in (201, 409):
            repositorio.acrescentar_acesso(pedido_id, "criados", descrever_acesso("email", email))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível criar a conta {email}")


async def garantir_github(client: httpx.AsyncClient, pedido_id: str, email: str, time: str) -> None:
    for _ in range(TENTATIVAS):
        resposta = await _chamar(
            client,
            pedido_id,
            "github",
            "adicionar_membro",
            f"{time}:{email}",
            "PUT",
            f"/github/times/{time}/membros/{email}",
        )
        if resposta is not None and resposta.status_code == 200:
            repositorio.acrescentar_acesso(pedido_id, "criados", descrever_acesso("github", time))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível adicionar {email} ao time {time}")


async def garantir_chat(client: httpx.AsyncClient, pedido_id: str, email: str, canal: str) -> None:
    chave = f"{pedido_id}:chat:{canal}:{email}"
    for _ in range(TENTATIVAS):
        if any(registro.get("email") == email for registro in await listar_chat(client, pedido_id, canal)):
            repositorio.acrescentar_acesso(pedido_id, "criados", descrever_acesso("chat", canal))
            return
        resposta = await _chamar(
            client,
            pedido_id,
            "chat",
            "adicionar_membro",
            f"{canal}:{email}",
            "POST",
            f"/chat/canais/{canal}/membros",
            json={"email": email},
            headers={"Idempotency-Key": chave},
        )
        if resposta is not None and resposta.status_code in (200, 201):
            repositorio.acrescentar_acesso(pedido_id, "criados", descrever_acesso("chat", canal))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível incluir {email} no canal {canal}")


async def garantir_papel(client: httpx.AsyncClient, pedido_id: str, email: str, papel: str) -> None:
    for _ in range(TENTATIVAS):
        if any(item.get("papel") == papel for item in await listar_papeis(client, pedido_id, email)):
            repositorio.acrescentar_acesso(pedido_id, "criados", descrever_acesso("nuvem", papel))
            return
        resposta = await _chamar(
            client,
            pedido_id,
            "nuvem",
            "atribuir_papel",
            f"{email}:{papel}",
            "POST",
            "/nuvem/papeis",
            json={"email": email, "papel": papel},
        )
        if resposta is not None and resposta.status_code in (200, 201):
            repositorio.acrescentar_acesso(pedido_id, "criados", descrever_acesso("nuvem", papel))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível atribuir {papel} a {email}")


async def revogar_email(client: httpx.AsyncClient, pedido_id: str, email: str) -> None:
    for _ in range(TENTATIVAS):
        resposta = await _chamar(client, pedido_id, "email", "remover_conta", email, "DELETE", f"/email/contas/{email}")
        if resposta is not None and resposta.status_code in (204, 404):
            repositorio.acrescentar_acesso(pedido_id, "revogados", descrever_acesso("email", email))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível remover a conta {email}")


async def revogar_github(client: httpx.AsyncClient, pedido_id: str, email: str, time: str) -> None:
    for _ in range(TENTATIVAS):
        resposta = await _chamar(
            client,
            pedido_id,
            "github",
            "remover_membro",
            f"{time}:{email}",
            "DELETE",
            f"/github/times/{time}/membros/{email}",
        )
        if resposta is not None and resposta.status_code in (204, 404):
            repositorio.acrescentar_acesso(pedido_id, "revogados", descrever_acesso("github", time))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível remover {email} do time {time}")


async def revogar_chat(client: httpx.AsyncClient, pedido_id: str, email: str, canal: str) -> None:
    for _ in range(TENTATIVAS):
        resposta = await _chamar(
            client,
            pedido_id,
            "chat",
            "remover_membro",
            f"{canal}:{email}",
            "DELETE",
            f"/chat/canais/{canal}/membros/{email}",
        )
        if resposta is not None and resposta.status_code in (204, 404):
            repositorio.acrescentar_acesso(pedido_id, "revogados", descrever_acesso("chat", canal))
            return
        if not _transiente(resposta):
            resposta.raise_for_status()
    raise RuntimeError(f"não foi possível remover {email} do canal {canal}")


async def revogar_papeis(client: httpx.AsyncClient, pedido_id: str, email: str) -> None:
    for _ in range(TENTATIVAS):
        atribuicoes = await listar_papeis(client, pedido_id, email)
        if not atribuicoes:
            return
        interrompido = False
        for atribuicao in atribuicoes:
            resposta = await _chamar(
                client,
                pedido_id,
                "nuvem",
                "remover_atribuicao",
                atribuicao["id"],
                "DELETE",
                f"/nuvem/papeis/{atribuicao['id']}",
            )
            if resposta is not None and resposta.status_code in (204, 404):
                repositorio.acrescentar_acesso(pedido_id, "revogados", descrever_acesso("nuvem", atribuicao["papel"]))
                continue
            if _transiente(resposta):
                interrompido = True
                break
            resposta.raise_for_status()
        if not interrompido:
            continue
    if await listar_papeis(client, pedido_id, email):
        raise RuntimeError(f"ainda há papéis de nuvem para {email}")
