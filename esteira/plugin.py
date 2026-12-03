"""Plugin de trilha. A saída do agente é gravada à parte, no nó de conferência."""

from __future__ import annotations

from google.adk.agents.invocation_context import InvocationContext
from google.adk.events.event import Event
from google.adk.plugins.base_plugin import BasePlugin

from esteira import repositorio


class TrilhaPlugin(BasePlugin):
    def __init__(self) -> None:
        super().__init__(name="trilha")

    async def on_event_callback(self, *, invocation_context: InvocationContext, event: Event) -> Event | None:
        pedido_id = invocation_context.session.id
        if not repositorio.existe(pedido_id):
            return None
        chamadas = event.get_function_calls()
        if not chamadas:
            return None
        for chamada in chamadas:
            repositorio.registrar(
                pedido_id,
                "ferramenta" if chamada.name != "adk_request_input" else "pausa",
                {
                    "nome": chamada.name,
                    "id": chamada.id,
                    "argumentos": chamada.args,
                    "no": getattr(getattr(event, "node_info", None), "path", None),
                },
            )
        return None
