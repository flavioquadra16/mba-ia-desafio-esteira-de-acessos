# Esteira de acessos da Nimbus

Um pedido de RH em texto livre vira os acessos previstos na política, criados uma única vez. O modelo lê o pedido. A política decide o acesso. O código garante que ele aconteça uma vez só.

## Arquitetura

O grafo está em `esteira/fluxo.py`, na função `criar_aplicacao`. A API em `esteira/api.py` abre uma sessão do ADK por pedido e devolve quando o fluxo termina ou quando um ramo pede resposta humana.

```text
START
  -> interpretar_pedido          agente, uma volta, saída PedidoExtraido
  -> conferir                    código: MCP + política
       |-- perguntar ---------> interpretar_pedido     dado faltante ou inválido
       |-- email / github / chat / nuvem / decidir     admissão, em paralelo
       |         -> juntar_livres
       |         -> sensivel_github / sensivel_chat / sensivel_nuvem
       |         -> juntar_sensiveis
       |         -> concluir
       \-- revogar_email / revogar_github / revogar_chat / revogar_nuvem
                 -> juntar_desligamento
                 -> concluir
```

`interpretar_pedido` é um `Agent` em modo de uma volta, com `output_schema` e as ferramentas MCP `listar_times`, `consultar_time`, `listar_cargos` e `consultar_colaborador`. A temperatura é 0. Ele devolve tipo, nome, time, cargo, nível e e-mail, ou null quando o texto não fecha o dado. Não escolhe acesso.

`conferir` é um `FunctionNode`. Chama o mesmo servidor MCP de novo e só aceita time, cargo, nível e colaborador que a ferramenta confirma. A lista de acessos sai de `esteira/politica.py`, lendo `dados/politica.json`. O ramo seguinte depende de `ctx.route`: `perguntar`, `admissao` ou `desligamento`.

`perguntar` e `decidir_sensiveis` devolvem `RequestInput`. No ADK 2.2.0 isso pausa só o ramo que pediu a resposta. Na admissão, e-mail, GitHub, chat e nuvem seguem ao mesmo tempo; a junção `juntar_livres` espera os quatro e a decisão. Os acessos sensíveis só nascem depois dessa junção, nos nós `sensivel_github`, `sensivel_chat` e `sensivel_nuvem`, se o gestor aprovou.

O desligamento não passa pela política de criação. Quatro nós revogam, em paralelo, a conta, os times e os canais que aparecem na política e as atribuições de nuvem daquela pessoa.

A trilha fica em `var/esteira.sqlite`. O plugin `esteira/plugin.py` grava chamadas de ferramenta e pausas. O pedido estruturado é gravado dentro de `conferir`, porque a saída de um agente não chega ao plugin como saída de nó. A sessão do ADK fica em `var/sessoes.sqlite`, então a pausa continua depois de reiniciar a API. A resposta humana volta por `function_response` de `adk_request_input`, que é o mecanismo do próprio ADK para retomar fora do `adk web`.

## Garantias

1. Quem decide acesso é a política. `calcular_acessos` e `separar_sensiveis` em `esteira/politica.py` somam `todos`, `por_time` e `por_nivel` e separam `sensiveis`. `conferir`, em `esteira/fluxo.py`, chama essas funções e grava o plano. Os nós de provisionamento só percorrem esse plano. O modelo não tem ferramenta de escrita e o esquema de saída não tem campo de acesso.

2. Nada sensível sem o gestor. `decidir_sensiveis` em `esteira/fluxo.py` monta a pendência `aprovacao` com `gestor` e `acessos_sensiveis` e só então faz `RequestInput`. O `rerun_on_resume=True` faz o mesmo nó continuar depois do reinício, com a sessão em `var/sessoes.sqlite` e a pendência em `var/esteira.sqlite`. Recusa grava `aprovado: false` e os nós sensíveis retornam sem chamar o sistema. A API responde 409 em `esteira/api.py` quando a pendência já não está aberta.

3. Cada acesso acontece uma vez só. `esteira/provisionar.py` trata cada sistema do jeito que ele é. E-mail aceita 201 e 409. GitHub aceita o PUT idempotente. Chat consulta o canal e, se ainda não houver o e-mail, envia `Idempotency-Key` estável (`pedido:chat:canal:email`); em 503 ou 504 a próxima volta consulta de novo antes de criar. Nuvem consulta `GET /nuvem/papeis?email=` antes de cada POST, inclusive depois de um 504 que gravou e falhou. Nada é apagado para “desfazer” duplicata. Remoções repetem até 204 ou 404.

4. Os quatro sistemas em paralelo. A rota `admissao` em `criar_aplicacao` dispara os cinco nós no mesmo passo do grafo. `max_concurrency` fica ilimitado. Cada escrita leva cerca de 800 ms no simulador, então chamadas de sistemas diferentes se sobrepõem no registro. A junção é o `JoinNode` `juntar_livres`. O mesmo desenho vale para a revogação, com `juntar_desligamento`.

5. Desligamento não deixa sobra. `recursos_da_politica` em `esteira/politica.py` junta times e canais de todos os blocos, inclusive sensíveis. `revogar_email`, `revogar_github`, `revogar_chat` e `revogar_nuvem` em `esteira/fluxo.py` usam só o e-mail da pessoa. A nuvem apaga as atribuições devolvidas por `GET /nuvem/papeis?email=`. Outro e-mail não entra na chamada. 503 e 504 repetem até a lista ficar vazia.

O diretório não é lido de `dados/diretorio.json`. `esteira/diretorio.py` abre `http://localhost:8765/mcp` com o cliente MCP, e o agente usa `McpToolset` no mesmo endereço. As consultas aparecem em `var/diretorio-consultas.log`.

Uma limitação do ADK 2.2.0: a repetição nativa do `RetryConfig` reexecuta o nó inteiro, e a nuvem duplicaria se o POST fosse cego. A repetição ficou dentro de `esteira/provisionar.py`, com leitura antes da escrita. Outra: o plugin não vê a saída estruturada do agente como saída de nó. Por isso `conferir` grava `pedido_extraido` e `pedido_estruturado` na trilha.

## Como rodar

Pré-requisitos: Python 3.12 ou superior, [uv](https://docs.astral.sh/uv/) e uma chave do Google AI Studio. Os serviços da Nimbus e a API sobem a partir da raiz do repositório, em terminais separados. O diretório precisa estar no ar antes da API, porque o agente conecta no MCP na subida.

```bash
copy .env.example .env
```

No Linux e no macOS, o equivalente é `cp .env.example .env`.

No `.env`, preencha `GOOGLE_API_KEY`. As variáveis são:

- `GOOGLE_API_KEY`: chave do Google AI Studio
- `GOOGLE_GENAI_USE_VERTEXAI`: `FALSE` para usar o AI Studio
- `GEMINI_MODEL`: modelo do agente que lê o pedido; o padrão é `gemini-3.5-flash-lite`
- `NIMBUS_SISTEMAS_URL`: padrão `http://localhost:8100`
- `NIMBUS_DIRETORIO_MCP_URL`: padrão `http://localhost:8765/mcp`

```bash
uv sync
uv run nimbus-sistemas
uv run nimbus-diretorio
uv run nimbus-api
```

A API fica em `http://localhost:8000`. `POST /pedidos` recebe `{"texto": "..."}`. `POST /pedidos/{pedido_id}/respostas` recebe `{"pendencia_id": "...", "resposta": {"texto": "..."}}` ou `{"aprovado": true}`. `GET /pedidos/{pedido_id}` e `GET /pedidos/{pedido_id}/trilha` consultam o pedido e a auditoria.
