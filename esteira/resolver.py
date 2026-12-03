"""Confere tipo, pessoa, time, cargo e nível no diretório. Não inventa valor."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from esteira.diretorio import chamar

_NIVEL = {
    "junior": "junior",
    "jr": "junior",
    "pleno": "pleno",
    "plena": "pleno",
    "senior": "senior",
}
_NOME = re.compile(
    r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç'-]+(?:[ \t]+[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\wÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç'-]+)+)"
)


def normalizar(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.strip().casefold())
    return "".join(caractere for caractere in decomposto if not unicodedata.combining(caractere))


def _flex(token: str) -> str:
    if len(token) > 3 and token.endswith("a"):
        return token[:-1] + "o"
    return token


def email_de(nome: str) -> str:
    partes = normalizar(nome).split()
    return f"{partes[0]}.{partes[-1]}@nimbus.dev"


def _tokens(texto: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalizar(texto))


def _contem_frase(texto: str, frase: str) -> bool:
    palavras = _tokens(frase)
    if not palavras:
        return False
    haystack = _tokens(texto)
    for inicio in range(len(haystack) - len(palavras) + 1):
        if haystack[inicio : inicio + len(palavras)] == palavras:
            return True
    return False


def _flex_igual(esquerda: list[str], direita: list[str]) -> bool:
    if len(esquerda) != len(direita):
        return False
    return all(_flex(a) == _flex(b) for a, b in zip(esquerda, direita))


def _texto_original(texto: str) -> str:
    return texto.split("\nResposta do RH:", 1)[0]


def _nome_no_texto(texto: str) -> str | None:
    encontrados = _NOME.findall(_texto_original(texto))
    if not encontrados:
        return None
    return max(encontrados, key=len)


def _tipo_no_texto(texto: str) -> str | None:
    base = normalizar(texto)
    admissao = "admiss" in base or "contrat" in base
    desligamento = "deslig" in base or "demiss" in base or "offboard" in base
    if admissao and not desligamento:
        return "admissao"
    if desligamento and not admissao:
        return "desligamento"
    return None


def _nivel_no_texto(texto: str, niveis: list[str]) -> str | None:
    palavras = set(_tokens(texto))
    achados = []
    for palavra in palavras:
        canonico = _NIVEL.get(palavra)
        if canonico in niveis and canonico not in achados:
            achados.append(canonico)
    if len(achados) == 1:
        return achados[0]
    return None


def _casar_lista(texto: str, candidatos: list[dict[str, str]]) -> str | None:
    achados: list[str] = []
    for candidato in candidatos:
        for campo in ("id", "nome"):
            if _contem_frase(texto, candidato[campo]) or _flex_igual(_tokens(texto), _tokens(candidato[campo])):
                if candidato["id"] not in achados:
                    achados.append(candidato["id"])
                break
            else:
                tokens_texto = _tokens(texto)
                tokens_campo = _tokens(candidato[campo])
                for inicio in range(len(tokens_texto) - len(tokens_campo) + 1):
                    if _flex_igual(tokens_texto[inicio : inicio + len(tokens_campo)], tokens_campo):
                        if candidato["id"] not in achados:
                            achados.append(candidato["id"])
                        break
    if len(achados) == 1:
        return achados[0]
    return None


async def _time_confirmado(valor: str | None) -> dict[str, Any] | None:
    if not valor:
        return None
    resposta = await chamar("consultar_time", {"nome_ou_id": valor})
    if resposta.get("encontrado"):
        return resposta
    return None


async def _colaborador_confirmado(valor: str | None) -> dict[str, Any] | None:
    if not valor:
        return None
    resposta = await chamar("consultar_colaborador", {"nome_ou_email": valor})
    if resposta.get("encontrado"):
        return resposta
    return None


def _proposta(proposta: dict[str, Any] | None) -> dict[str, Any]:
    return proposta or {}


async def resolver(texto: str, proposta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Devolve um pedido canônico ou uma pergunta ao RH.

    O texto e a proposta do agente só viram time, cargo, nível ou pessoa
    depois que o servidor MCP confirma o valor.
    """
    dados = _proposta(proposta)
    catalogo = await chamar("listar_cargos")
    times = (await chamar("listar_times"))["times"]
    cargos = catalogo["cargos"]
    niveis = catalogo["niveis"]

    tipo = dados.get("tipo") if dados.get("tipo") in ("admissao", "desligamento") else None
    tipo = tipo or _tipo_no_texto(texto)
    # O e-mail sai do nome escrito pelo RH. A resposta posterior não pode trocá-lo.
    nome = _nome_no_texto(texto) or (dados.get("nome") or "").strip()

    if tipo is None:
        return {"completo": False, "mensagem": "O pedido é uma admissão ou um desligamento?"}
    if not nome:
        return {"completo": False, "mensagem": "Qual é o nome completo da pessoa?"}

    if tipo == "desligamento":
        colaborador = await _colaborador_confirmado(nome)
        if colaborador is None and dados.get("email"):
            colaborador = await _colaborador_confirmado(dados["email"])
        if colaborador is None:
            colaborador = await _colaborador_confirmado(email_de(nome))
        if colaborador is None:
            return {
                "completo": False,
                "mensagem": f"Não encontrei {nome} no diretório. Qual é o nome ou o e-mail?",
            }
        return {
            "completo": True,
            "pedido": {
                "tipo": "desligamento",
                "pessoa": colaborador["nome"],
                "email": colaborador["email"],
                "time": colaborador["time"],
                "cargo": colaborador["cargo"],
                "nivel": colaborador["nivel"],
            },
        }

    time = await _time_confirmado(dados.get("time"))
    if time is None:
        identificado = _casar_lista(texto, times)
        time = await _time_confirmado(identificado)
    if time is None:
        citado = (dados.get("time") or "").strip()
        if citado:
            mensagem = f"Não encontrei o time {citado} no diretório. Qual é o time de {nome}?"
        else:
            mensagem = f"Qual é o time do {nome}?"
        return {"completo": False, "mensagem": mensagem}

    cargo_id = None
    if dados.get("cargo"):
        for cargo in cargos:
            if normalizar(dados["cargo"]) in (normalizar(cargo["id"]), normalizar(cargo["nome"])):
                cargo_id = cargo["id"]
                break
            if _flex_igual(_tokens(dados["cargo"]), _tokens(cargo["nome"])):
                cargo_id = cargo["id"]
                break
    if cargo_id is None:
        cargo_id = _casar_lista(texto, cargos)
    if cargo_id is None:
        citado = (dados.get("cargo") or "").strip()
        if citado:
            mensagem = f"Não encontrei o cargo {citado} no diretório. Qual é o cargo de {nome}?"
        else:
            mensagem = f"Qual é o cargo de {nome}?"
        return {"completo": False, "mensagem": mensagem}

    nivel = dados.get("nivel")
    if isinstance(nivel, str):
        nivel = _NIVEL.get(normalizar(nivel), nivel if normalizar(nivel) in niveis else None)
    else:
        nivel = None
    if nivel not in niveis:
        nivel = _nivel_no_texto(texto, niveis)
    if nivel not in niveis:
        return {"completo": False, "mensagem": f"Qual é o nível de {nome}? Júnior, pleno ou sênior."}

    return {
        "completo": True,
        "pedido": {
            "tipo": "admissao",
            "pessoa": nome,
            "email": email_de(nome),
            "time": time["id"],
            "cargo": cargo_id,
            "nivel": nivel,
            "gestor": time["gestor"],
        },
    }
