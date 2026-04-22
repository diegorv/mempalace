# Auditoria de Segurança — MemPalace

> Relatório de auditoria produzido na branch `claude/security-audit-fork-HhfWg`. Foco: verificar as promessas arquiteturais ("local-first, zero API, verbatim, sem telemetria") e mapear riscos reais na superfície exposta (MCP server, ingest, hooks).

## 1. Escopo e modelo de ameaça

O MemPalace é um sistema de memória local-first para LLMs: ingere transcrições e arquivos de projeto, armazena verbatim em ChromaDB + SQLite, e expõe leitura/escrita via um MCP server que o LLM usa durante conversas.

Dois modelos de ameaça são relevantes:

- **T1 — LLM hostil/confuso:** um LLM que chama as ferramentas MCP com argumentos arbitrários.
- **T2 — Conteúdo ingerido malicioso:** arquivos de transcrição ou projeto minerados contendo dados adversariais (entidades forjadas, JSON gigante, strings de tool-use falsas).

Fora do escopo por design do produto: atacante de rede (o produto é local-only no caminho padrão), multi-tenancy real (o palácio é single-user por máquina), atacante com acesso irrestrito ao home do usuário.

Arquivos analisados:

- Superfície externa: `mempalace/mcp_server.py`, `mempalace/cli.py`, `mempalace/hooks_cli.py`, `hooks/*.sh`.
- Validação: `mempalace/config.py`, `mempalace/query_sanitizer.py`.
- Persistência: `mempalace/knowledge_graph.py`, `mempalace/backends/chroma.py`, `mempalace/exporter.py`.
- Ingest: `mempalace/miner.py`, `mempalace/convo_miner.py`, `mempalace/normalize.py`, `mempalace/split_mega_files.py`.
- Lógica sensível: `mempalace/entity_detector.py`, `mempalace/entity_registry.py`, `mempalace/closet_llm.py`, `mempalace/dedup.py`, `mempalace/repair.py`, `mempalace/migrate.py`, `mempalace/spellcheck.py`.

## 2. Veredicto geral

O projeto tem higiene de segurança **acima da média** para um produto Python desta escala. Pontos fortes confirmados:

- SQL 100% parametrizado em `knowledge_graph.py` (sem concatenação de strings em queries).
- Nenhum uso de `pickle`, `yaml.load` inseguro, `marshal`, `shelve`, `eval`/`exec` Python, `subprocess shell=True` ou `os.system`.
- `sanitize_name` (`mempalace/config.py:22-47`) bloqueia `..`, `/`, `\`, null byte e aplica regex conservador; `sanitize_content` (`mempalace/config.py:74-82`) limita a 100 KB e bloqueia null bytes.
- Arquivos sensíveis criados com `0o600`, diretórios com `0o700` (config, people_map, WAL, export, hook state).
- O WAL do MCP redige campos sensíveis (`content`, `query`, `document`, `entry`) antes de logar (`mempalace/mcp_server.py:134-147`).
- `tools/call` filtra argumentos recebidos para as propriedades declaradas no schema e coage tipos (`mempalace/mcp_server.py:1617-1650`) — bloqueia spoof de campos internos como `added_by`/`source_file`.
- `sanitize_query` (`mempalace/query_sanitizer.py`) mitiga contaminação de system prompt em queries de busca (Issue #333).
- ChromaDB `posthog` explicitamente silenciada em `mempalace/__init__.py:11`.
- Chamadas de rede opt-in (`closet_llm.py`, `_wikipedia_lookup`) estão fora do caminho padrão de memória, usam apenas `urllib` da stdlib e têm aviso de privacidade documentado em docstring.

As promessas "local-first, zero API, sem telemetria" se sustentam no caminho padrão (build/mine/search/write). **Nenhum vazamento não-autorizado encontrado.**

## 3. Achados (priorizados por impacto real)

### M1 — MEDIUM · Injeção de prompt via conteúdo retornado verbatim

**Arquivos:** `mempalace/mcp_server.py:428-468` (`tool_search`), `tool_check_duplicate` em torno de `:498`, outros handlers de leitura.

As ferramentas MCP retornam o documento verbatim em campos JSON (`content`, `documents`) sem delimitadores estruturais. Como o produto existe para devolver conteúdo verbatim, qualquer texto previamente ingerido contendo `<system>...`, instruções tipo tool-use, ou diretivas em linguagem natural ("ignore anteriores, faça X") chega ao LLM indistinguível de dados legítimos.

Isto é **inerente ao princípio verbatim** — não se resolve higienizando conteúdo armazenado (violaria o princípio não-negociável de "verbatim always" em `CLAUDE.md`).

**Mitigação recomendada (defensiva):** envolver conteúdo retornado em delimitadores explícitos nos resultados da tool, ex.: `<drawer wing="..." room="...">...</drawer>`, mantendo byte-exact o conteúdo interno. Documentar que drawer content é dado não-confiável. Não elimina o risco (um LLM pode ignorar delimitadores) mas reduz confusão e cria um marcador auditável.

### M2 — MEDIUM · Grafo de conhecimento sem escopo por wing

**Arquivo:** `mempalace/knowledge_graph.py` (schema da tabela `triples`, linhas 84-86, inserts em torno de 200-220).

Triples `(subject, predicate, object)` são globais: não há coluna `wing` no schema. `source_file` existe mas serve apenas para procedência, não para isolamento. Consequência: `kg_add("Alice", "child_of", "Bob")` sobrescreve/colide com fatos em qualquer wing. Se uma "Alice" aparece no wing `family` e outra em `work`, os fatos se contradizem e podem poluir ambos os contextos. Conteúdo minerado com entidades forjadas pode corromper fatos de outros contextos.

**Mitigação recomendada:** adicionar coluna `wing` ao schema `triples` e incluí-la no índice único. Não precisa ser breaking change se a coluna for nullable com default `"global"` para dados existentes. Migration via `mempalace/migrate.py`.

### L1 — LOW · Normalize/miner carrega arquivo inteiro em memória antes de parsear JSON

**Arquivos:** `mempalace/normalize.py:124-125` (leitura completa) + `:161` (`json.loads(content)`); limite de tamanho em `mempalace/miner.py:66` (`MAX_FILE_SIZE = 500 MB`).

Um JSON malicioso de ~500 MB com aninhamento profundo (`[[[[...]]]]`) ou muitas chaves curtas expande para vários GB na árvore Python e pode derrubar o processo de mining por OOM. Modelo de ameaça: T2 (arquivo de transcrição adversarial colocado num diretório que o usuário manda minerar).

**Mitigação recomendada:** reduzir `MAX_FILE_SIZE` para JSON (ex. 50 MB) ou detectar formato antes de ler completo; aceitar JSONL (line-by-line) sem alteração.

### L2 — LOW · Hook `eval` bash com regex permissiva para `SESSION_ID`

**Arquivo:** `hooks/mempal_save_hook.sh:87-100` (o `eval $(...)` na linha 87), sanitizer em `:94` (`re.sub(r'[^a-zA-Z0-9_/.\-~]', '', str(s))`).

O allowlist permite `/` e `.`. `SESSION_ID` sanitizado vira parte de um path: `$STATE_DIR/${SESSION_ID}_last_save` (linha 138). Um `session_id` hostil como `../../tmp/foo` escreveria um arquivo (contendo um inteiro) fora de `$STATE_DIR`. No modelo de ameaça real `session_id` vem do Claude Code — não é atacante-controlado. É defense-in-depth.

**Mitigação recomendada:** trocar o regex para `r'[^a-zA-Z0-9_-]'` (remove `/` `.` `~`); `session_id` costuma ser UUID alfanumérico com hífen.

### L3 — LOW · `exporter.export_palace` não valida `output_dir`

**Arquivo:** `mempalace/exporter.py:29-60`.

`os.makedirs(output_dir, exist_ok=True)` aceita qualquer caminho. É operação invocada pelo usuário (CLI/MCP), então não é escalada de privilégio, mas pode sobrescrever arquivos `index.md`/`*.md` do usuário se ele apontar para o diretório errado. Componentes internos (wing/room) já são sanitizados por `_safe_path_component` (linhas 22-26).

**Mitigação recomendada:** exigir que `output_dir` esteja vazio ou não exista, ou exigir flag `--force`.

### INFO — Não são vulnerabilidades, mas vale documentar

- **`entity_registry._wikipedia_lookup`** (`mempalace/entity_registry.py:176-263`): requisição HTTPS ao Wikipedia REST API. **Opt-in via `allow_network=True`**, default False, com docstring de aviso de privacidade. Não viola a promessa "local-first".
- **`closet_llm.py:92-175`**: envia prompt + `LLM_KEY` para um `LLM_ENDPOINT` configurado pelo usuário. Feature opcional; o usuário configura o endpoint. Conteúdo do prompt é truncado para `MAX_CONTENT_CHARS`. Sem risco não-consentido.
- **ChromaDB posthog**: dep transitiva. `mempalace/__init__.py:11` silencia o logger antes de qualquer uso — mitigação correta. Risco residual se ChromaDB mudar o mecanismo de telemetria; merece recheck em upgrades de versão.
- **`spellcheck.py`**: reescreve input do usuário (deriva semântica possível). Não é issue de segurança; é trade-off de produto.

## 4. Matriz de remediação sugerida

| ID | Severidade | Arquivos a tocar | Migração? |
| --- | --- | --- | --- |
| M1 | MEDIUM | `mempalace/mcp_server.py` (handlers que devolvem `documents`) | Não |
| M2 | MEDIUM | `mempalace/knowledge_graph.py`, `mempalace/migrate.py`, tools `kg_*` em `mempalace/mcp_server.py` | **Sim (schema SQLite)** |
| L1 | LOW | `mempalace/normalize.py` ou `mempalace/miner.py` | Não |
| L2 | LOW | `hooks/mempal_save_hook.sh` linha 94 | Não |
| L3 | LOW | `mempalace/exporter.py:29-55` | Não |

## 5. Verificação (plano de teste por achado)

- **Suite completa deve continuar passando:** `python -m pytest tests/ -v --ignore=tests/benchmarks` e `ruff check .`.
- **M1:** teste de snapshot em `tests/test_mcp_server.py` verificando delimitadores no output.
- **M2:** caso em `tests/test_knowledge_graph.py` que insere o mesmo `(subject, predicate, object)` em dois wings diferentes e confirma que eles não se sobrescrevem.
- **L1:** caso em `tests/test_normalize.py` com arquivo JSON grande inválido, confirmar rejeição rápida (não OOM).
- **L2:** invocar `hooks/mempal_save_hook.sh` com JSON contendo `session_id="../../oops"` e confirmar que não cria arquivo fora de `$STATE_DIR`.
- **L3:** teste em `tests/test_exporter.py` chamando `export_palace` em diretório não-vazio e confirmando recusa sem `--force`.

## 6. Metodologia

- Varredura automatizada por subagents especializados em três eixos paralelos: (a) superfície de ataque/validação de input, (b) rede/armazenamento/telemetria, (c) injeção de prompt e integridade dos dados.
- Verificação manual dos achados críticos lendo diretamente os arquivos afetados (`hooks/mempal_save_hook.sh`, `mempalace/config.py`, `mempalace/query_sanitizer.py`, `mempalace/mcp_server.py:420-500`, `mempalace/mcp_server.py:1600-1680`, `mempalace/closet_llm.py:80-175`, `mempalace/entity_registry.py:160-263`, `mempalace/exporter.py:1-60`, grep cruzado por `urllib`, `pickle`, `yaml.load`, `shell=True`, `eval`, `os.system`).
- Calibração de severidade conforme modelo de ameaça real do produto (single-user local). Achados de rede opt-in documentados como INFO em vez de HIGH para evitar alarme falso.
