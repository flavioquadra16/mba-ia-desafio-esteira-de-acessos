"""Pedido, pendência e trilha duráveis. Sobrevive ao reinício da API."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
CAMINHO_BANCO = RAIZ / "var" / "esteira.sqlite"

_lock = threading.Lock()


def _agora() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _conectar() -> sqlite3.Connection:
    CAMINHO_BANCO.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(CAMINHO_BANCO, check_same_thread=False)
    conexao.row_factory = sqlite3.Row
    conexao.execute(
        """
        CREATE TABLE IF NOT EXISTS pedidos (
            id TEXT PRIMARY KEY,
            situacao TEXT NOT NULL,
            pendencia TEXT,
            pedido TEXT,
            criados TEXT NOT NULL,
            revogados TEXT NOT NULL,
            invocation_id TEXT,
            texto TEXT NOT NULL,
            plano TEXT,
            decisao TEXT,
            atualizado TEXT NOT NULL
        )
        """
    )
    conexao.execute(
        """
        CREATE TABLE IF NOT EXISTS trilha (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pedido_id TEXT NOT NULL,
            horario TEXT NOT NULL,
            etapa TEXT NOT NULL,
            detalhe TEXT NOT NULL
        )
        """
    )
    return conexao


def criar_pedido(pedido_id: str, texto: str) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                """
                INSERT INTO pedidos (
                    id, situacao, pendencia, pedido, criados, revogados,
                    invocation_id, texto, plano, decisao, atualizado
                ) VALUES (?, 'em_andamento', NULL, NULL, '[]', '[]', NULL, ?, NULL, NULL, ?)
                """,
                (pedido_id, texto, _agora()),
            )


def existe(pedido_id: str) -> bool:
    with _lock:
        with _conectar() as conexao:
            linha = conexao.execute("SELECT 1 FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
    return linha is not None


def _linha(pedido_id: str) -> sqlite3.Row | None:
    with _conectar() as conexao:
        return conexao.execute("SELECT * FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()


def _json(valor: str | None) -> Any:
    if not valor:
        return None
    return json.loads(valor)


def obter(pedido_id: str) -> dict[str, Any] | None:
    with _lock:
        linha = _linha(pedido_id)
    if linha is None:
        return None
    return {
        "pedido_id": linha["id"],
        "situacao": linha["situacao"],
        "pendencia": _json(linha["pendencia"]),
        "pedido": _json(linha["pedido"]),
        "acessos": {"criados": _json(linha["criados"]) or [], "revogados": _json(linha["revogados"]) or []},
        "invocation_id": linha["invocation_id"],
        "texto": linha["texto"],
        "plano": _json(linha["plano"]),
        "decisao": _json(linha["decisao"]),
    }


def resposta_publica(pedido: dict[str, Any]) -> dict[str, Any]:
    situacao = pedido["situacao"]
    if situacao == "em_andamento":
        situacao = "aguardando_resposta" if pedido["pendencia"] else "em_andamento"
    return {
        "pedido_id": pedido["pedido_id"],
        "situacao": situacao,
        "pendencia": pedido["pendencia"],
        "pedido": pedido["pedido"],
        "acessos": pedido["acessos"],
    }


def definir_invocation(pedido_id: str, invocation_id: str) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                "UPDATE pedidos SET invocation_id = ?, atualizado = ? WHERE id = ?",
                (invocation_id, _agora(), pedido_id),
            )


def anexar_texto(pedido_id: str, resposta: str) -> str:
    with _lock:
        with _conectar() as conexao:
            linha = conexao.execute("SELECT texto FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
            texto = f"{linha['texto']}\nResposta do RH: {resposta}"
            conexao.execute(
                "UPDATE pedidos SET texto = ?, atualizado = ? WHERE id = ?",
                (texto, _agora(), pedido_id),
            )
    return texto


def definir_pendencia(pedido_id: str, pendencia: dict[str, Any]) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                "UPDATE pedidos SET situacao = 'aguardando_resposta', pendencia = ?, atualizado = ? WHERE id = ?",
                (json.dumps(pendencia, ensure_ascii=False), _agora(), pedido_id),
            )


def limpar_pendencia(pedido_id: str) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                "UPDATE pedidos SET pendencia = NULL, situacao = 'em_andamento', atualizado = ? WHERE id = ?",
                (_agora(), pedido_id),
            )


def guardar_pedido(pedido_id: str, pedido: dict[str, Any], plano: dict[str, Any]) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                "UPDATE pedidos SET pedido = ?, plano = ?, atualizado = ? WHERE id = ?",
                (json.dumps(pedido, ensure_ascii=False), json.dumps(plano, ensure_ascii=False), _agora(), pedido_id),
            )


def guardar_decisao(pedido_id: str, decisao: dict[str, Any]) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                "UPDATE pedidos SET decisao = ?, atualizado = ? WHERE id = ?",
                (json.dumps(decisao, ensure_ascii=False), _agora(), pedido_id),
            )


def acrescentar_acesso(pedido_id: str, campo: str, item: str) -> None:
    if campo not in ("criados", "revogados"):
        raise ValueError(campo)
    with _lock:
        with _conectar() as conexao:
            linha = conexao.execute(f"SELECT {campo} FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
            itens = json.loads(linha[campo])
            if item not in itens:
                itens.append(item)
            conexao.execute(
                f"UPDATE pedidos SET {campo} = ?, atualizado = ? WHERE id = ?",
                (json.dumps(itens, ensure_ascii=False), _agora(), pedido_id),
            )


def concluir(pedido_id: str) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                """
                UPDATE pedidos
                SET situacao = 'concluido', pendencia = NULL, atualizado = ?
                WHERE id = ?
                """,
                (_agora(), pedido_id),
            )


def falhar(pedido_id: str, motivo: str) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                """
                UPDATE pedidos
                SET situacao = 'falhou', pendencia = NULL, atualizado = ?
                WHERE id = ?
                """,
                (_agora(), pedido_id),
            )
    registrar(pedido_id, "falha", {"motivo": motivo})


def registrar(pedido_id: str, etapa: str, detalhe: Any) -> None:
    with _lock:
        with _conectar() as conexao:
            conexao.execute(
                "INSERT INTO trilha (pedido_id, horario, etapa, detalhe) VALUES (?, ?, ?, ?)",
                (pedido_id, _agora(), etapa, json.dumps(detalhe, ensure_ascii=False)),
            )


def trilha(pedido_id: str) -> list[dict[str, Any]] | None:
    if not existe(pedido_id):
        return None
    with _lock:
        with _conectar() as conexao:
            linhas = conexao.execute(
                "SELECT horario, etapa, detalhe FROM trilha WHERE pedido_id = ? ORDER BY id",
                (pedido_id,),
            ).fetchall()
    return [{"horario": linha["horario"], "etapa": linha["etapa"], "detalhe": json.loads(linha["detalhe"])} for linha in linhas]
