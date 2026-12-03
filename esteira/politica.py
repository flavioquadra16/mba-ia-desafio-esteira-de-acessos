"""Aplica dados/politica.json. O modelo não escolhe, acrescenta nem remove acesso."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
CAMINHO_POLITICA = RAIZ / "dados" / "politica.json"


def carregar_politica() -> dict[str, Any]:
    return json.loads(CAMINHO_POLITICA.read_text(encoding="utf-8"))


def _unir(camadas: tuple[dict[str, Any], ...], chave: str) -> list[str]:
    vistos: list[str] = []
    for camada in camadas:
        for item in camada.get(chave, []):
            if item not in vistos:
                vistos.append(item)
    return vistos


def calcular_acessos(politica: dict[str, Any], time: str, nivel: str) -> dict[str, Any]:
    """Soma o bloco de todos, o do time e o do nível."""
    camadas = (
        politica.get("todos", {}),
        politica.get("por_time", {}).get(time, {}),
        politica.get("por_nivel", {}).get(nivel, {}),
    )
    return {
        "email": any(camada.get("email", False) for camada in camadas),
        "times_github": _unir(camadas, "times_github"),
        "canais": _unir(camadas, "canais"),
        "papeis_nuvem": _unir(camadas, "papeis_nuvem"),
    }


def _marcar(valores: list[str], sensiveis: set[str]) -> tuple[list[str], list[str]]:
    livres = [valor for valor in valores if valor not in sensiveis]
    protegidos = [valor for valor in valores if valor in sensiveis]
    return livres, protegidos


def separar_sensiveis(politica: dict[str, Any], acessos: dict[str, Any]) -> dict[str, Any]:
    sensiveis = politica.get("sensiveis", {})
    github_livre, github_sensivel = _marcar(acessos["times_github"], set(sensiveis.get("times_github", [])))
    canais_livres, canais_sensiveis = _marcar(acessos["canais"], set(sensiveis.get("canais", [])))
    papeis_livres, papeis_sensiveis = _marcar(acessos["papeis_nuvem"], set(sensiveis.get("papeis_nuvem", [])))
    return {
        "livres": {
            "email": bool(acessos["email"]),
            "times_github": github_livre,
            "canais": canais_livres,
            "papeis_nuvem": papeis_livres,
        },
        "sensiveis": {
            "email": False,
            "times_github": github_sensivel,
            "canais": canais_sensiveis,
            "papeis_nuvem": papeis_sensiveis,
        },
    }


def recursos_da_politica(politica: dict[str, Any]) -> dict[str, list[str]]:
    """Times, canais e papéis que aparecem em qualquer bloco, inclusive sensíveis."""
    blocos = [politica.get("todos", {}), politica.get("sensiveis", {})]
    blocos.extend(politica.get("por_time", {}).values())
    blocos.extend(politica.get("por_nivel", {}).values())
    return {
        "times_github": _unir(tuple(blocos), "times_github"),
        "canais": _unir(tuple(blocos), "canais"),
        "papeis_nuvem": _unir(tuple(blocos), "papeis_nuvem"),
    }


def descrever_acesso(sistema: str, recurso: str) -> str:
    return f"{sistema}:{recurso}"
