# Roadmap — Suporte completo para português do Brasil + inglês

> Companion do PR #1 (auditoria de segurança). Enquanto a auditoria verificou que o núcleo está sólido, este roadmap mapeia o trabalho específico para elevar a qualidade em corpus bilíngue pt-BR + en ao mesmo nível de um corpus só em inglês.
>
> Documento de planejamento — **não altera código**. Cada frente abaixo pode virar um PR independente.

## Motivação

O MemPalace já tem i18n para entity detection em pt-BR (`mempalace/i18n/pt-br.json`), mas três camadas continuam predominantemente inglês:

1. **Embedder default** — `all-MiniLM-L6-v2` é treinado em inglês; retrieval cross-lingual degrada significativamente.
2. **AAAK emotion/flag signals** — dicionários hardcoded em `dialect.py`.
3. **Entity disambiguation para nomes ambíguos** — `COMMON_ENGLISH_WORDS` e padrões de contexto só cobrem inglês.

Este documento quantifica cada frente e dá uma ordem de execução.

## Frente 1 — Embedder multilíngue (CRÍTICA)

**Status hoje:** `mempalace/backends/chroma.py:537-538` cria a collection sem passar `embedding_function=`, então ChromaDB cai no default `all-MiniLM-L6-v2` (384 dim, contexto 256 tokens, inglês-first).

**Problema:** um drawer em pt-BR dizendo "autenticação" não se aproxima no espaço vetorial do drawer em inglês "authentication" — recall cross-lingual fica na casa de 50-60%, contra ~90% intra-língua.

**Alvo sugerido:** `intfloat/multilingual-e5-small`.

Por quê:
- **384 dim** — mantém a mesma dimensionalidade do MiniLM, evitando ajustes em dedup threshold (`dedup.py`) e outros consumidores.
- **512 tokens de contexto** (2× o atual) — drawers médios passam inteiros sem truncamento silencioso.
- Treinado em ~100 idiomas incluindo pt-BR, com qualidade comparável a BGE-base.
- **ONNX oficial publicado** — roda com `onnxruntime` que já é dependência transitiva do ChromaDB; sem adicionar dep nova.
- Licença MIT.

Alternativa pesada: `multilingual-e5-base` (768 dim, qualidade maior, rebuild obrigatório em todos os consumers de dim).

**Arquivos a tocar:**

| Arquivo | Mudança |
| --- | --- |
| `mempalace/backends/chroma.py:537-538` | Plugar `embedding_function=` custom quando config não usar o default |
| `mempalace/config.py` | Adicionar `embedding_model` property (env > file > default), expondo `MEMPALACE_EMBEDDING_MODEL` |
| `mempalace/backends/base.py:54` | Já existe `EmbedderModelMismatch` — reutilizar para detectar palácios criados com outro modelo |
| `mempalace/migrate.py` | Adicionar migration `model_swap` que detecta mismatch e força rebuild |
| `mempalace/onboarding.py` | Oferecer a escolha no setup interativo |
| `pyproject.toml` | Dep opcional `sentence-transformers` ou wrapper onnxruntime direto |

**Requisitos de modelo e5 específicos:**
- Wrapper precisa adicionar prefixos `"query: "` antes de queries e `"passage: "` antes de drawers ao gerar embeddings. Isso é requisito do modelo — sem os prefixos a qualidade cai.

**Custos:**
- **Rebuild obrigatório** do palácio: embeddings MiniLM e e5 não são comparáveis no mesmo `hnsw:space=cosine`.
- Dedup threshold (`dedup.py`) pode precisar recalibração — distribuição de distâncias muda entre modelos.
- Download único de ~120 MB de pesos ONNX.

**Verificação:**
- Rodar `tests/benchmarks/convomem_bench.py` e `tests/benchmarks/locomo_bench.py` com corpus bilíngue antes/depois e comparar recall@5, recall@10.
- Suíte existente: `python -m pytest tests/ -v --ignore=tests/benchmarks` continua passando (embedder é plugável, não muda interface).

**Esforço estimado:** 1-2 dias de trabalho focado.

## Frente 2 — Entity detection pt-BR via i18n (PRONTA, falta expor)

**Status hoje:** já funciona — `mempalace/i18n/pt-br.json` contém `entity.person_verb_patterns`, `dialogue_patterns`, `pronoun_patterns`, `project_verb_patterns`, `stopwords`, e regex de candidato `[A-ZÀ-Ú][a-zà-ÿ]{1,19}`. `entity_detector.detect_entities(paths, languages=("en", "pt-br"))` une os padrões.

A config já aceita `MEMPALACE_ENTITY_LANGUAGES="en,pt-br"` ou `entity_languages: ["en", "pt-br"]` em `config.json` (`mempalace/config.py:201-216`).

**Gap:** não está exposto no onboarding interativo nem documentado prominente no README.

**Arquivos a tocar:**

| Arquivo | Mudança |
| --- | --- |
| `mempalace/onboarding.py` | Perguntar quais idiomas minerar, sugerir `["en", "pt-br"]` como opção bilíngue |
| `README.md` | Documentar `MEMPALACE_ENTITY_LANGUAGES` na seção de configuração |
| `docs/` ou `CLAUDE.md` | Seção "usando em idiomas além do inglês" |

**Custos:** zero — só documentação e UX de setup.

**Esforço estimado:** 2-4 horas.

## Frente 3 — Extrair dicionários hardcoded para i18n (OPCIONAL)

**Problema:** dois módulos têm dicionários inglês-only que o sistema i18n ainda não cobre:

### 3a. `mempalace/dialect.py:97-158`

- `_EMOTION_SIGNALS` — `{"decided": "determ", "worried": "anx", "confused": "confuse", ...}` — detecta emoções em conteúdo durante a compressão AAAK.
- `_FLAG_SIGNALS` — `{"decided": "DECISION", "founded": "ORIGIN", "api": "TECHNICAL", ...}` — marca flags semânticas.

**Impacto em pt-BR:** frases como "decidi migrar para Postgres" não disparam `DECISION`; "fiquei preocupado" não dispara `anx`. A AAAK ainda funciona (tópicos e citações são language-agnostic), mas perde camadas de metadado em conteúdo português puro.

**Correção:**
1. Extrair os dois dicts para a seção `aaak` de cada `mempalace/i18n/<lang>.json`.
2. Em `dialect.py`, carregar via `get_entity_patterns` analogamente ao que `entity_detector` já faz.
3. Espelhar entradas em `pt-br.json`: `"decidi" → "DECISION"`, `"escolhi" → "DECISION"`, `"preocupado" → "anx"`, `"frustrado" → "frust"`, etc.

### 3b. `mempalace/entity_registry.py:31-124`

- `COMMON_ENGLISH_WORDS` — palavras ambíguas tipo `may`, `grace`, `hope`, `hunter` que parecem nomes mas geralmente não são. Flag interno "AMBIGUOUS" que exige contexto confirmatório.
- `PERSON_CONTEXT_PATTERNS` / `CONCEPT_CONTEXT_PATTERNS` — regex que decidem se "Grace" num texto é a pessoa Grace ou a palavra "grace".

**Impacto em pt-BR:** nomes próprios que colidem com substantivos comuns (`Graça`, `Esperança`, `Fé`, `Céu`, `Estrela`, `Rosa`, `Violeta`, `Abril`, `Maio`) passam direto sem a camada de desambiguação — viram pessoas sempre, mesmo quando o contexto é abstrato ("pela graça de Deus").

**Correção:**
1. Extrair `COMMON_ENGLISH_WORDS` e os dois dicts de patterns para `i18n/<lang>.json` sob uma nova seção `registry`.
2. Carregar na classe `EntityRegistry` com suporte a múltiplos idiomas simultâneos (mesma estratégia do entity_detector).
3. Em `pt-br.json`, adicionar pelo menos: substantivos-como-nomes (`graça`, `esperança`, `fé`, `céu`, `rosa`, `abril`, `maio`), padrões de contexto pessoal (`"{name} disse"`, `"com {name}"`, `"meu filho {name}"`), e padrões de contexto conceitual (`"pela {name} de"`, `"em {name}"`, `"sem {name}"`).

**Esforço estimado:** 1-2 dias para as duas 3a + 3b, com bateria de testes para cobrir os falsos positivos conhecidos.

## Ordem de execução sugerida

1. **Frente 2** primeiro (2-4h) — ganho imediato, zero risco, documenta capability já existente.
2. **Frente 1** (1-2 dias) — maior ganho de qualidade de retrieval. É o que realmente movimenta o recall cross-lingual.
3. **Frente 3** (1-2 dias) opcional — polimento de AAAK e desambiguação. Só vale depois que o usuário sentir falta em uso real.

## Verificação end-to-end

Após cada frente:

```bash
# Lint + format
ruff check .
ruff format --check .

# Test suite (exclui benchmarks que exigem datasets externos)
python -m pytest tests/ -v --ignore=tests/benchmarks

# Smoke test bilíngue (depois de reindex):
mempalace mine <corpus_pt_en>
mempalace search "autenticação"         # deve trazer drawers em en também
mempalace search "authentication"        # deve trazer drawers em pt-BR também
```

Para regressão de Frente 1, comparar recall@k de benchmarks antes/depois num corpus misto.

## Referências no código

- Embedder atual: `mempalace/backends/chroma.py:537-538`
- Detecção de mismatch já existente: `mempalace/backends/base.py:54` (`EmbedderModelMismatch`)
- i18n loading: `mempalace/i18n/__init__.py` e `mempalace/entity_detector.py:36, 122-161`
- Config hierarchy (env > file > default): `mempalace/config.py:145-216`
- Pt-BR i18n existente: `mempalace/i18n/pt-br.json`
- Onboarding: `mempalace/onboarding.py`
