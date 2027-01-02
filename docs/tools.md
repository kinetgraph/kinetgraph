<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# Tools

`Tool` é a forma padronizada que sistemas do FMH usam para
invocar capacidades side-effectful (fiscal authority, banco, ERP,
HTTP, etc.). A ideia central: **sistemas puros emitem um
evento, um adapter com resiliência executa a chamada e
emite o resultado**. O sistema que pediu nunca chama
I/O diretamente.

> **Sobre Tools concretas**: o framework define o contrato
> (`@tool_worker`) e o adapter (`WorkerManager`), mas
> **não traz Tools concretas**. Essas vivem em pacotes
> adicionais:
>
> - [fmh_agents](../../fmh_agents/) — `LiteLLMTool`,
>   `CachingLLMTransport`, Roles semânticas.
> - Pacotes externos hipotéticos — `fmh_crm_hubspot`,
>   `fmh_bank_itau`, etc.
>
> Aplicações que não precisam de LLM/CRM/ERP podem
> implementar Tools próprias e registrar direto no
> `WorkerManager` deste framework. Veja
> [ADR-009](../../fmh_agents/ADRs/ADR-009-Tool-Tiers.md)
> para a convenção **opcional** de tipos de Tool
> (Tipo A — transporte, Tipo B — capability, Tipo C —
> domínio).

Este documento cobre:

1. O contrato de uma tool (`@tool_worker`) e o registro (`WorkerManager`).
2. O fluxo via EventLog (`requested` → `completed` / `failed` / `args_invalid`).
3. O adapter: o consume loop do `WorkerManager`.
4. Como escrever uma tool real e onde plugar resiliência.
5. A biblioteca de extração de argumentos
   (`kntgraph.knowledge.extraction`).
6. Como o `FalkorDBProjector` indexa tool calls.

> **Pré-requisitos**
>
> - Redis Streams rodando.
> - `pip install 'kntgraph[falkordb]'` somente se quiser
>   grafo de tool calls.

---

## 1. O contrato de uma tool

Uma tool é uma classe decorada com `@tool_worker` (ADR-036) que expõe
`invoke`. O decorator injeta `name`, `description` e `input_schema` --
este último derivado, via Pydantic, dos parâmetros **tipados** de
`invoke` -- e valida que `invoke` aceita `idempotency_key`:

```python
from kntgraph.tools import tool_worker


@tool_worker(name="invoice.issue", description="Emite um documento fiscal.")
class InvoiceIssueTool:
    def __init__(self, endpoint: str, timeout: float = 30.0) -> None:
        self._endpoint = endpoint
        self._timeout = timeout

    async def invoke(
        self, *, idempotency_key: str, xml_b64: str, tp_amb: int
    ) -> Ok | Err:
        ...
```

- Sem estado: o framework trata a tool como opaca, lê
  `name` / `description` / `input_schema` / `idempotent`
  e chama `invoke`.
- O retorno é `Result[Any, ToolError]`: nunca levanta
  exceções de negócio -- empacote em `Err(ToolError(...))`.
- `input_schema` vem da assinatura: um `invoke(**kwargs)` sem
  anotações gera um schema vazio, e o `WorkerManager.register`
  recusa uma classe sem o decorator.
- Idempotência:
  - **Por chamada** -- toda tool recebe `idempotency_key`
    (igual ao `event_id` do `tool.<name>.requested`). Tools
    naturalmente idempotentes podem ignorar; tools com
    side-effect não-idempotente (PIX, TED, mutação de
    arquivo fora de transação) **devem** deduplicar por
    essa chave. Detalhes em `docs/checkpoints.md`.
  - **Por ferramenta** -- `idempotent=True` no decorator
    (ADR-075 §3.3) declara se o framework pode re-dispatchar
    a tool em caminhos de recuperação (TTL sweeper, reaper).
    Default `True`; opt-out explícito para side-effects não
    repetíveis (`bank.transfer`, `pix.send`). O
    `ToolCallTTLSweeperSystem` lê essa flag e roteia para
    DLQ em vez de re-dispatch quando `False`
    (ADR-075 §2.3.2).

### Convenção de nomes

`provider.action` em `lower_snake_case`:

| Tool | Significa |
|------|-----------|
| `invoice.issue`  | Emite um documento fiscal via serviço externo |
| `invoice.query`  | Consulta status de um documento emitido |
| `erp.create_invoice` | Cria fatura no ERP |
| `bank.get_balance` | Saldo da conta |
| `bank.transfer` | PIX/TED (NÃO idempotente — cuidado) |

---

## 2. Registro e roteamento

O registro é o `WorkerManager`; o roteamento é o `ToolRouter`.
`ToolRegistry` e `ToolInvoker` foram removidos na v0.18 (ADR-066) -- o
mapa das quebras está em [migration.md](migration.md).

```python
from kntgraph.tools import ToolRouter, WorkerManager
from kntgraph.tools.acl import default_acl

manager = WorkerManager(redis, event_log=log, key_prefix="knt")
manager.register(InvoiceIssueTool, acl=default_acl())

manager.names()  # ["invoice.issue"]
manager.get("invoice.issue")  # a classe
manager.list_descriptors()  # [ToolDescriptor, ...]
```

- `acl` é **obrigatório**: `default_acl()` para o baseline do framework,
  um `ToolACL` mais estrito para tools por tenant, ou `None` para opting
  out explícito (que é o que omitir o kwarg significava antes da v0.30).
- `ToolRouter(redis, key_prefix=..., dedup=True)` encaminha cada
  `tool.<name>.requested` para a fila `knt:tools:<name>:queue`, onde o
  `WorkerManager` a consome.

## 3. O fluxo via EventLog

```
+---------------------+       +---------------------+
| Sistema (puro)      |       | Adapter (WorkerMgr) |
| World → list[Event] |       |  + circuit breaker) |
+----------+----------+       +----------+----------+
           |                             |
           | 1. emite                    |
            |    "tool.invoice.issue     |
            v                             |
+---------------------+                  |
|  EventLog           |  2. adapter       |
|  (Redis Streams)    |     lê            |
+----------+----------+------------------+
            ^                             |
            | 3. emite                    |
            |    "tool.invoice.issue     |
           |     .completed" | ".failed" |
           +-----------------------------+
                     | 4. sistema reativo
                       consome o resultado
```

Convenção de `event_type` (helper `ToolEventType`):

| Etapa | event_type |
|-------|------------|
| Sistema pede | `tool.<name>.requested` |
| Tool retornou Ok | `tool.<name>.completed` |
| Tool retornou Err | `tool.<name>.failed` |
| Args inválidos (convenção) | `tool.<name>.args_invalid` |

O `data` do evento `.completed`:

```python
{
    "request_id": "<event_id do .requested>",
    "tool": "<name>",
    "result": <valor retornado pelo invoke>,
    "latency_ms": 12.3,
}
```

O `data` do `.failed`:

```python
{
    "request_id": "<event_id do .requested>",
    "tool": "<name>",
    "error": "mensagem",
    "latency_ms": 9.8,  # opcional
}
```

### `.args_invalid`

O `event_type` existe como convenção (`ToolEventType.args_invalid`), mas
**o framework não o emite**: quem o produzia era o hook do `ToolInvoker`,
removido na v0.18. Hoje uma tool que rejeita os próprios argumentos
retorna `Err(ToolError(...))` e o `WorkerManager` publica
`tool.<name>.failed`. Uma aplicação que queira o evento separado valida
os args antes de emitir o `tool.<name>.requested` e publica
`tool.<name>.args_invalid` por conta própria.

### Idempotência

- O `event_id` do `.requested` é determinístico
  (`causation_id` + tool + args) → o EventLog dedupe.
- O adapter é invocado **no máximo uma vez** por request.
- O `.completed` / `.failed` também tem `event_id`
  determinístico: re-invocar produz o mesmo resultado.

### `idempotency_key` (at-least-once → at-most-once)

O EventLog cobre dedup **dentro do Redis**. Mas side effects
externos (PIX, HTTP, DB) ficam de fora. Para esses, o
`WorkerManager` passa `idempotency_key` -- o `event_id` do
`.requested` -- em **toda** chamada, e o decorator exige que
`invoke` a aceite:

```python
async def invoke(self, *, idempotency_key: str, **kwargs):
    # idempotency_key = str(request.event_id)
    # Estável entre re-dispatches: dispatcher restart
    # → mesmo .requested event_id → mesma chave
    ...
```

**Tools com side effects externos** (bank, payment) **DEVEM**
implementar dedup por `idempotency_key`. Tools read-only podem
ignorar, mas devem aceitar o parâmetro.

Veja [checkpoints.md §5](./checkpoints.md#5-idempotency_key-em-tools)
para a discussão completa e exemplos de implementação
(bank transfer com dedup, contratos de crash safety).

---

## 4. Escrevendo uma tool

```python
import httpx
from kntgraph.core.result import Ok, Err, ToolError
from kntgraph.tools import tool_worker


@tool_worker(
    name="invoice.issue",
    description="Emite um documento fiscal via serviço externo.",
)
class InvoiceIssueTool:
    def __init__(self, endpoint: str, timeout: float = 30.0):
        self._endpoint = endpoint
        self._timeout = timeout

    async def invoke(
        self, *, idempotency_key: str, xml_b64: str, tp_amb: int
    ) -> Ok | Err:
        if not xml_b64 or tp_amb not in (1, 2):
            return Err(ToolError("invalid_args"))
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as cli:
                r = await cli.post(
                    self._endpoint,
                    json={"xml": xml_b64, "tpAmb": tp_amb},
                )
            if r.status_code != 200:
                return Err(ToolError(f"invoice.issue http {r.status_code}: {r.text}"))
            return Ok(r.json())
        except httpx.TimeoutException:
            return Err(ToolError("invoice.issue_timeout"))
        except Exception as e:
            return Err(ToolError(f"invoice.issue_unexpected: {e!r}"))
```

Regras práticas:

1. **Nunca levante exceção de negócio** — use `Err(ToolError)`.
   Exceções são para bugs; falhas esperadas viram `Err`.
2. **Timeouts curtos** — defina em todas as chamadas de rede.
3. **Documente idempotência** — afeta retry e circuit breaker.
4. **Pense em PII/secrets** — não logue o `data` inteiro,
   use `structlog` com campos específicos.

---

## 5. O adapter: `WorkerManager`

O `WorkerManager` **é** o adapter. `start()` cria o consumer group de
cada tool registrada e sobe um consume loop e um reaper loop por tool;
cada `tool.<name>.requested` é despachado pela estratégia de execução
declarada (veja [tool_execution.md](tool_execution.md)) e publica
`tool.<name>.completed` / `.failed`. O gate 1 (ACL) roda no despacho.

```python
manager = WorkerManager(redis, event_log=log)
manager.register(InvoiceIssueTool, acl=default_acl())

await manager.start()   # consome as filas de cada tool
...
await manager.stop()
```

`ToolInvoker` foi removido na v0.18: o laço de adapter que o exemplo
antigo mostrava é o consume loop do manager.

## 6. Extração de argumentos

O hook `pre_invoke_args_extractor` do `ToolInvoker` não existe mais. A
extração é uma biblioteca em `kntgraph.knowledge.extraction`: os
contratos são `ArgumentExtractor`, `IntentClassifier` e
`EntityExtractor`, com implementações regex (sem dependências) e GLiNER2
(opt-in, extra `kntgraph[gliner]`), e o subpacote `argument` traz
`SchemaArgumentExtractor`, `FieldFinder`, `walk_schema` e `coerce`.

A aplicação compõe a extração **antes** de emitir o
`tool.<name>.requested`; o framework não injeta nada no caminho da tool.
O contrato e os backends estão em [routing.md](routing.md).

## 7. Resiliência

O `WorkerManager` traz retry (`retries` no decorator, default 3) e o
reaper de requests expirados; **não** traz circuit breaker. Em produção:

1. Envolva `tool.invoke(**kwargs)` com o circuit breaker do
   `fmh_backend.resilience` (veja [resilience.md](./resilience.md)).
2. Adicione retry idempotente (apenas para tools marcadas
   como safe-retry).
3. Timeouts por tool, não globais.
4. Em falha catastrófica (circuit aberto): o sistema
   **continua funcionando** — basta o `.failed` ser
   emitido. Sistemas puros downstream decidem o que fazer
   (replay, dead-letter, fallback).

```python
from kntgraph.resilience.circuit_breaker import CircuitBreaker
from kntgraph.resilience.retry import retry

breaker = CircuitBreaker(failure_threshold=5, recovery_time_s=30)


@retry(max_attempts=3, backoff="exponential")
async def safe_invoke(tool, **kwargs):
    return await breaker.call(tool.invoke, **kwargs)
```

---

## 8. Timeout da tool (ADR-085 §3.2)

Uma tool que demora mais que o `reaper_idle_time` global (300 s)
é **reclaimada enquanto ainda roda** — a mesma requisição
executa duas vezes, em paralelo. A tool declara o próprio
orçamento de latência, e o reaper aplica:

```python
from kntgraph.tools import tool_worker


@tool_worker(name="document_parser", timeout_seconds=900)
class DocumentParser:
    async def invoke(self, *, idempotency_key: str) -> Result[dict, ToolError]: ...
    async def invoke(self, *, idempotency_key: str) -> Result[dict, ToolError]:
        ...
```

O reaper deriva o deadline do timestamp da requisição mais o
timeout declarado:

```
requested_at + timeout − now
```

**Não há wiring.** A tool declara, o framework aplica. O
`ToolRouter` não sabe nada sobre tempo de execução — ele escreve
a requisição na fila e nada mais.

Uma tool que não declara timeout usa o `reaper_idle_time` global.

---

## 9. Tool calls no grafo (FalkorDB)

O `FalkorDBProjector` (veja [graphrag.md](./graphrag.md))
indexa **toda chamada de tool** completada ou falhada:

```cypher
(t:ToolCall {
    id, tool, request_id, status, latency_ms, agent_id
})
(a:Agent)-[:CALLED]->(t)
```

Consultas úteis:

```cypher
// Tools mais chamadas nas últimas 24h
MATCH (a:Agent)-[:CALLED]->(t:ToolCall)
WHERE t.status = 'completed'
  AND t.latency_ms > 1000
RETURN t.tool, count(*) AS n
ORDER BY n DESC
LIMIT 10;
```

```cypher
// Taxa de falha por tool
MATCH (a:Agent)-[:CALLED]->(t:ToolCall)
RETURN t.tool,
       sum(CASE WHEN t.status = 'failed' THEN 1 ELSE 0 END) AS fails,
       count(*) AS total
ORDER BY fails DESC;
```

---

## 10. Testes

```bash
uv run --package kntgraph pytest \
    fmh_backend/tests/unit/tools/ -v
```

Os testes usam tools fake (sem I/O real). Para testar
tools que falam HTTP, use `httpx.MockTransport` ou
`aioresponses` — o adapter em si já está coberto.

---

## 11. Veja também

- [routing.md](./routing.md) — semantic routing (M1 intent + M2 args)
- [security/authorization.md](./security/authorization.md) §0 —
  the two real gates for tool access (RBAC of the request +
  persona of the agent)
- [graphrag.md](./graphrag.md) — projeção de tool calls no FalkorDB.
- [resilience.md](./resilience.md) — circuit breaker, retry, timeout.
- [checkpoints.md](./checkpoints.md) — `idempotency_key` em tools
  e checkpoints duráveis do dispatcher.
- [ADR-004 §2.3: Tools são Protocol no core](../ADRs/ADR-004-Memory-Tools-Knowledge.md#23-tools-são-protocol-no-core-com-resiliência)
- [ADR-013](../../fmh_agents/ADRs/ADR-013-Semantic-Routing-GLiNER2.md) —
  decisão completa do semantic routing
- [fmh_agents](../../fmh_agents/) — pacote opcional com
  `LiteLLMTool` e Roles
- [ADR-009](../../fmh_agents/ADRs/ADR-009-Tool-Tiers.md) —
  hierarquia opcional de Tools (Tipo A/B/C)
- [Tool Protocol](../../src/fmh_backend/tools/protocol.py)
- [Tool Invoker](../../src/fmh_backend/tools/invoker.py)
- [Core Result (Railway)](../../src/fmh_backend/core/result.py)
