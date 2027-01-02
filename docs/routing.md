<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# Semantic routing (ADR-013) — o que existe hoje

> A arquitetura que este ADR descrevia saiu: `kntgraph.agents.roles` e o
> `SemanticRoutingRole` foram removidos na v0.9.0 (ADR-041), e
> `ToolRegistry`/`ToolInvoker` na v0.18 (ADR-066). O mapa das quebras
> está em [migration.md](migration.md).

O que sobreviveu são os **contratos de extração**, hoje em
`kntgraph.knowledge.extraction`:

| Contrato | O que faz | Implementações |
|---|---|---|
| `IntentClassifier` | classifica o texto num intent (`Classification`, `IntentScore`) | `SLMIntentClassifier` (GLiNER2 por default), regex |
| `ArgumentExtractor` | extrai os slots de um `input_schema` (`ArgExtraction`, `ExtractedArg`) | `SLMArgumentExtractor`, `SchemaArgumentExtractor`, `RegexFieldFinder` |
| `EntityExtractor` | entidades tipadas do payload | `HeuristicEntityExtractor`, `GlinerEntityAdapter` |

Não há compositor: a aplicação liga classificador e extrator no seu
caminho de entrada e emite `tool.<name>.requested`. O framework não
injeta extração no caminho da tool.

Os consumidores hoje são o `FalkorDBProjector` (entidades), o
`SolutionExtractor` (tags) e o `SemanticRoutingRoleSystem`, que vive em
`kntgraph.agents.role_systems` -- pacote **depreciado**, com remoção
devida (veja [migration.md](migration.md)).
