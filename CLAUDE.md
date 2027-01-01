# CLAUDE.md — EmuPipeline v5

Guia rápido para sessões do Claude Code neste repositório.

## Comandos essenciais

```bash
# Roda todos os testes (unit + integration + e2e)
pytest

# Só unit tests (rápido)
pytest tests/unit/ -v

# Um arquivo específico
pytest tests/unit/test_processor.py -v

# Com cobertura mínima (75% — falha o build se abaixo)
pytest --cov-fail-under=75

# Linter
ruff check src/ tests/

# Metas de cobertura por módulo (depois do pytest com --cov)
.github/scripts/coverage_gates.sh

# Type checker (só src/, não tests/)
mypy src/emupipeline/

# Teste de mutação dos módulos de segurança (~2 min; meta: zero sobreviventes)
.github/scripts/mutation_gate.sh
```

## Arquitetura

```
src/emupipeline/
├── core/           biblioteca interna — não editar sem testes
│   ├── config.py           parse() valida; load_config() → AppConfig imutável (do banco)
│   ├── config_schema.py    schema pydantic: cada campo com descrição (a tela é gerada daqui)
│   ├── config_labels.py    nome em português de cada campo (a tela mostra; campo novo entra aqui)
│   ├── settings.py         banco de configurações com histórico (~/.config/emupipeline, D23)
│   ├── dat_manager.py      DatMaster: busca exata/fuzzy (search_scored) + identity
│   ├── titles.py           título de capa × DAT: subtítulo, outro nome, número (D36)
│   ├── needs.py            o que falta para um step rodar (painel e --pipeline)
│   ├── dat_cache.py        cache de DAT em SQLite (.cache/dat-cache.db)
│   ├── dat_parser.py       Leitor de DAT em streaming (rom/disk com size/crc/sha1/md5)
│   ├── execution_mode.py   ExecutionMode enum + AuditReport thread-safe
│   ├── processor.py        BaseProcessor — herdar para novos steps
│   ├── pipeline.py         Pipeline — executor ÚNICO de steps (CLI, menu e painel web)
│   ├── favorites.py        favoritos: steps, ordem e opções com nome (tabela no settings.db, D37)
│   ├── context.py          run_overrides(threads=…) — valores só desta execução
│   ├── run_context.py      RunContext (run_id, config, lixeira) + activate()
│   ├── paths.py            guarda de caminhos + walk_files (único varredor de pastas)
│   ├── trash.py            pasta de originais ao lado do arquivo + restore/purge (D21)
│   ├── state.py            estado local em SQLite (.emupipeline/state.db)
│   ├── done.py             o que cada step já produziu (não processa duas vezes, D22)
│   ├── runlock.py          lock da biblioteca entre processos (execução real, restaurar, apagar)
│   ├── space.py            não grava sem espaço: reserva de 1 GB (replace_in_place)
│   ├── archives.py         zips de ROMs: CRCs do índice e leitura do conteúdo, uma vez por arquivo
│   ├── verify.py           verifica a saída lendo o conteúdo (imagem, vídeo, CHD…)
│   ├── media.py            faixas e duração de um vídeo (ffprobe)
│   ├── imaging.py          ImageMagick: único motor de imagem (política + limites)
│   ├── magick/policy.xml   política do ImageMagick (formatos permitidos, sem URL/script)
│   ├── presets.py          registro fechado de operações + presets embutidos (D8, D20)
│   ├── triage.py           classes (small/blank/blurry/pixel_art) e duplicatas (D10–D12)
│   ├── hashing.py          hash de arquivo (único lugar); remember() = um hash por conteúdo por arquivo do lote
│   ├── exec.py             programa externo (único lugar): run, lines, spawn
│   ├── limits.py           limites de tempo do config em minutos (0 = sem limite) e a mensagem (D32)
│   ├── progress.py         ProgressTracker, nomes legíveis (stat_label), CSV por arquivo
│   ├── romcheck.py         pasta de ROMs × DAT pelo conteúdo (step 3)
│   ├── romset.py           quais jogos do DAT vão (BIOS, clones, nodump) + relatório do igir (D30)
│   ├── registry.py         @register + autodiscover() via entry-points
│   ├── transaction.py      StagingTransaction + atomic_write(discard_existing=…)
│   └── env_checker.py      Verificação de dependências externas
├── tools/          ferramentas externas (emupipeline tools)
│   ├── manifest.py         ToolSpec de cada ferramenta: binários, versão, fonte, pacotes
│   ├── locate.py           binary_path(): config → gerenciada → /opt/<x> → PATH
│   ├── sources.py          versão mais nova: GitHub releases, npm, página HTML (só HTTPS)
│   ├── installer.py        baixa, confere checksum, extrai, troca `current`, cria links
│   ├── prefix.py           destino system (/opt) ou user (~/.local); auto = user no SteamOS
│   └── cli.py              emupipeline tools …  (--json: um evento por linha, usado pelo painel)
├── catalog/        catálogo de ROMs entre dispositivos (emupipeline catalog)
│   ├── db.py               schema SQLite + connect() (PRAGMA user_version)
│   ├── dats.py             import_dat(): DAT → tabelas dat/dat_game/dat_rom
│   ├── identify.py         zip/7z/CHD/raw/cue → FileReport (só lê, nunca levanta)
│   ├── scanner.py          varredura incremental; só grava no catalog.db
│   ├── systems.py          nome de pasta → sistema (PS1 → psx)
│   ├── status.py           consultas de resumo
│   ├── diff.py             compare(): o que falta em cada dispositivo (pelo conteúdo)
│   └── cli.py              subcomandos (despachado por cli.main quando argv[1] == "catalog")
├── dats/           DATs da internet: manifest.py (fontes), store.py (baixar, versões, lock), cli.py (emupipeline dats)
├── archive/        pack.py (pacote com manifesto e SHA256SUMS), cli.py (emupipeline archive pack|verify); só empacota, não envia
├── config/cli.py   emupipeline config show|get|set|unset|history|restore|import|export
├── favorites/cli.py  emupipeline favorites list | save | delete
├── trash/cli.py    emupipeline trash list | restore | purge
├── steps/
│   ├── step_*.py           Cada step herda BaseProcessor + usa @register
│   ├── step_upscale.py     upscayl-bin (único upscaler) + rota pela triagem (D18, D19)
│   ├── preset_step.py      base comum dos steps 13 e 16 (aplica um preset, no lugar)
│   ├── step_presets.py     aplica um preset em paths.images, no lugar (D22)
│   ├── step_triage.py      triagem: só relata (CSV + HTML, D11)
│   └── step_normalize.py   capas/logos/telas para uma tela de 1920x1080 (D16, D34)
├── upscale_bench.py  emupipeline upscale-bench: tempo e erro de cada modelo
└── web/            painel web (emupipeline --web), extra [web]
    ├── runner.py           JobManager: roda steps em thread, publica eventos (sem FastAPI)
    ├── server.py           FastAPI: /api/* + SSE em /api/events + arquivos de ui/
    ├── tools_jobs.py       roda `python -m emupipeline tools … --json` (com pkexec p/ /opt)
    ├── security.py         checagem de Origin + CSP e cabeçalhos em toda resposta
    ├── preview.py          prévia antes/depois de um preset (só pastas do config, cache limitado)
    ├── settings_api.py     tela Configurações: ler, gravar (422/409), histórico, seletor de pasta
    ├── originals_api.py    originais: listar, restaurar, apagar (o mesmo core.trash do terminal)
    ├── command_jobs.py     upscale-bench, catalog scan/import-dat, dats fetch, archive pack como subprocesso (5 comandos fixos)
    ├── idle.py             encerra comando/instalação calados por tempo demais (IdleGuard)
    ├── triage_view.py      triagem: CSV mais novo + miniaturas (ImageMagick) em cache limitado
    └── ui/                 index.html, app.js, theme.js, areas.js (áreas e tema, D38), sequence.js,
                            settings.js, originals.js, commands.js, triage.js,
                            style.css (sem framework, sem build)
tests/
├── unit/           isolados, sem I/O real de subprocess
├── integration/    steps reais se comunicando (DAT + imagens + filesystem)
├── e2e/            filesystem real, sem ferramentas externas (ffmpeg/igir mockados)
├── conventions/    regras deste arquivo checadas por AST (test_rules.py, test_single_source.py)
│                   e os guias (test_docs.py)
└── test_isolation_guard.py   a suíte não toca a configuração real (config.yaml e settings.db)
scripts/bench_fuzzy.py  benchmark difflib × rapidfuzz (D17)
```

Guias do usuário: `README.md` (curto) e `docs/*.md`, em inglês no estilo ASD-STE100. Mudou um
step, uma opção ou uma tela: mude o guia (`tests/conventions/test_docs.py` confere frases, links,
imagens, chaves e a tabela de steps).

Decisões de projeto (lixeira, verificação, pins, configuração no banco…): `docs/DECISIONS.md`.

## Princípios (EVS-WO-003)

| Princípio | Teste |
|---|---|
| **Uma ferramenta por função, sem fallback (D13).** Cada função tem um especialista (imagem: ImageMagick; upscale: upscayl-bin; vídeo: ffmpeg; CHD: chdman…). Faltou o especialista: o step para com a instrução de instalação; nunca faz uma versão pior do trabalho. | `tests/conventions/test_single_source.py::test_no_optional_fallbacks`, `::test_open_folder_uses_only_xdg_open` |
| **Uma implementação por função (D14).** Hash de arquivo só em `core/hashing.py`; programa externo só por `core/exec.py`; tamanho legível só em `core/progress.human_size`; `which` só em `tools/locate.py`; percorrer pasta do usuário só por `core.paths.walk_files` (pula pastas ocultas, como a de originais). | `test_single_source.py::test_file_hashes_only_in_core_hashing`, `::test_external_programs_only_through_core_exec`, `::test_human_size_only_in_core_progress`, `::test_which_only_in_tools_locate`, `::test_recursive_walk_only_in_core_paths` |
| **Todo teste nasce vermelho (D15).** Rode o teste novo antes da mudança e veja falhar pelo motivo que ele descreve; só então implemente. No commit, registre `Vermelho: <teste> — <falha>`. Ao reescrever um teste, plante o defeito no código e confirme que ele pega. Mutante equivalente: `# pragma: no mutate — motivo`. | `.github/scripts/mutation_gate.sh` (zero sobreviventes em trash, paths, archives, presets, verify, imaging, hashing, exec, run_context, done, settings, space, runlock e os módulos web originals_api, command_jobs, triage_view, settings_api, e dats/store, archive/pack); `test_rules.py::test_suppressions_have_a_reason` |

Nos testes, programas externos são simulados num ponto só: o fixture `programs`
(`tests/conftest.py::FakePrograms`) substitui `core.exec.subprocess.run`.

## Plataforma: só PC (D27)

O programa e o painel rodam no PC (Linux desktop). Não teste, não otimize e não escreva
código para Steam Deck nem para celular. Checagem de layout: tamanhos de janela de PC.

## Eficiência: trabalhar com memória, sem desperdício (regra do dono)

Ineficiência não é aceitável. Paralelismo não ganha tempo: os tokens acabam e o trabalho
para. Um agente sem memória relê o projeto do zero e repete o que já se sabe.

- Faça o trabalho na própria sessão, com o que já está no contexto. Não delegue a
  subagentes o que dá para fazer direto (correção, teste, revisão de um arquivo).
- Subagente só quando for indispensável, com escopo estreito e um alvo conhecido; nunca
  vários em paralelo "para cobrir tudo", nem auditorias amplas repetidas.
- Antes de um trabalho grande, estime o custo e avise o dono; ele decide.
- Foque no risco: perda de arquivo do usuário e segurança primeiro. Pare quando o retorno
  cair (achados só moderados/pequenos) e entregue.
- Leia só o trecho necessário (`grep`, `offset`/`limit`), não arquivos inteiros sem motivo.

## Regras de arquitetura (fase A)

- **Programas externos:** nunca `shutil.which("x")` nem `"ffmpeg"` fixo num step.
  Use `from emupipeline.tools.locate import binary_path, binary_or_name`.
  Ferramenta nova: declare em `tools/manifest.py` (binários, versão, fonte, pacotes).
- **Executar steps:** sempre por `core.pipeline.Pipeline`. Não escreva outro laço
  de execução. Um step termina com erro se levantar exceção, contar `error` nas
  stats ou gravar uma linha ERROR no log.
- **Threads:** leia `self.threads` (respeita `--threads` via `core.context`). Nunca
  altere `cfg` durante uma execução.

## Regras de segurança dos arquivos do usuário (EVS-WO-001)

Cada regra tem o teste que a faz valer. Quebrou o teste: a regra foi quebrada.

| Regra | Teste |
|---|---|
| Descartar arquivo do usuário só por `self.discard(path, reason=...)` (vai para `.emupipeline-original/` na pasta do arquivo, com `noload.txt`); nunca `unlink`/`os.remove`/`rmtree` direto num step | `tests/conventions/test_rules.py::test_user_files_are_discarded_only_through_trash`, `tests/unit/test_trash.py` |
| `atomic_write` sobre arquivo do usuário passa `discard_existing=` (o antigo vai para a lixeira) | `test_rules.py::test_atomic_write_over_user_files_passes_discard_existing` |
| Verificar a saída **lendo o conteúdo** (`core.verify`) antes de descartar o original; nunca só "código 0" ou tamanho | `tests/unit/test_verify.py`, `tests/unit/test_steps/test_convert.py::TestInPlace` |
| Caminho vindo do config passa por `core.paths` (`resolve_user_path`, `ensure_within`); pasta que um step apaga fica dentro do `base_dir`; `/` e a home são recusados | `tests/unit/test_paths.py` |
| Organize: planejar → decidir → colocar; exato vence aproximado; aproximado nunca sobrescreve arquivo que não colocamos | `tests/unit/test_steps/test_organize.py::TestPlanDecidePlace` |
| Uma execução que muda arquivos por vez, entre processos (`core.runlock`); gravar no lugar confere o espaço antes (`core.space`, reserva de 1 GB) | `tests/unit/test_runlock.py`, `tests/unit/test_pipeline.py::TestRunLock`, `tests/unit/test_space.py`, `tests/unit/test_steps/test_convert.py::TestNoSpace` |
| Nada se perde, em nenhum step e em nenhum momento (D33): step novo ou que muda arquivos entra na simulação com um arquivo do usuário em cada pasta que ele toca | `tests/integration/test_no_file_loss.py` |
| Step de imagem: animação fica de fora, a rotação é aplicada, o perfil de cor fica; o upscale confere que é a mesma imagem | `tests/integration/test_image_safety_real.py`, `tests/unit/test_imaging.py::TestSamePicture` |
| Lote em que tudo falha para sozinho (disjuntor, `safety.breaker`); mensagem começa com `aborted_by_breaker:` | `tests/unit/test_processor.py::TestBreaker`, `tests/unit/test_steps/test_compress.py::TestBreaker` |
| Ferramenta externa: versão e SHA-256 fixados em `tools/manifest.py`; sem checksum, recusa (a não ser `--allow-unverified` no terminal) | `tests/unit/test_tools/test_installer.py::TestPinnedVersions` |
| Programa externo só por `tools.locate` | `test_rules.py::test_external_programs_only_through_locate` |
| Painel: pedido que muda algo com `Origin` de fora → 403; CSP sem nada inline | `tests/unit/test_web_server.py::TestOriginAndHeaders` |
| Um step lê o config da execução (`self.config` / `self.context`); recarregar no meio não muda a execução | `tests/unit/test_pipeline.py::TestRunContext`, `::TestStepConfigComesFromRun` |
| Nada de `pickle` (cache e estado em SQLite; ver D6) | `test_rules.py::test_no_pickle_in_the_package` |
| A suíte nunca lê a configuração real (`config.yaml` nem `settings.db`) nem acessa a rede | `tests/test_isolation_guard.py` |
| Configuração só pelo `core.settings` (painel e `emupipeline config`): nada inválido é gravado, recusa campo a campo | `tests/unit/test_settings.py`, `tests/unit/test_web_server.py::TestSettings` |

## Regras de código

- **Type hints obrigatórios** em todos os métodos públicos e privados
- **Docstrings** em módulos, classes públicas e métodos públicos
- **Sem `print()`** em steps/core — usar `self.logger`; exceção: `cli.py`
  (`test_rules.py::test_no_print_outside_cli`)
- **Supressão com motivo**: `# noqa: X — motivo`, `# type: ignore[x]  # — motivo`
  (`test_rules.py::test_suppressions_have_a_reason`)
- **Operações destrutivas** (delete, overwrite) devem usar `atomic_write` ou
  `StagingTransaction`, e respeitar `ExecutionMode` antes de qualquer I/O
- **Linha máxima**: 100 caracteres (ruff)
- **Aspas**: duplas (ruff format)

## Regras de testes

- Um arquivo de teste por módulo: `step_convert.py` → `test_convert.py`
- Classes agrupadas por comportamento: `TestSmartSkip`, `TestDryRun`, `TestAuditMode`
- Usar fixtures do `conftest.py`: `tmp_project`, `sample_dat`, `config_factory`
- **Sempre mockar subprocess** — nunca chamar ffmpeg/igir/upscayl/magick em testes unitários
  (fixtures `programs` e `fake_magick`; o real fica em `tests/integration/`)
- Todo step destrutivo (`StepMeta(destructive=True)`) deve ter testes para os 3 modos:
  NORMAL, DRY_RUN, AUDIT (`test_rules.py::test_destructive_step_tested_in_three_modes`)
- Cobertura: meta geral no `pyproject.toml`; metas por arquivo em
  `.github/scripts/coverage_gates.sh` (lixeira, verificação e caminhos: todo ramo)

### Fixtures disponíveis (`conftest.py`)

```python
def test_exemplo(config_factory, tmp_project, sample_dat):
    cfg = config_factory()                        # config padrão
    cfg = config_factory({"videos": {"crf": 23}}) # com override de seção

    # tmp_project: Path com estrutura source/roms, output/images, etc.
    # sample_dat:  DAT XML com 4 jogos: sf2 (parent), sf2ce (clone),
    #              kof97, mahjong_game (blacklistado)
```

## Padrões obrigatórios por step

### Herdar BaseProcessor — todos os steps devem seguir este padrão

```python
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta

@register
class MeuStep(BaseProcessor):
    meta = StepMeta(
        id="meu_step",
        menu_number=12,
        label="Meu Step",
        group="Grupo",
        pipeline_order=120,
        position=65,  # lugar na sequência recomendada (sem ele: pipeline_order)
        after=(After("organize_images", "por que a ordem importa"),),  # só avisa (D37)
        needs=("paths.images",),  # entradas: sem elas o painel mostra "falta: …" (D35)
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: Optional[AuditReport] = None,
    ) -> None:
        super().__init__("MeuStep", mode=mode, audit=audit)
        # self.config, self.logger, self._mode, self._audit, self.name disponíveis

    def process_file(self, file_path: Path) -> str:
        # Stub obrigatório quando o step não usa scan()+run_parallel()
        return "not_applicable"
```

### ExecutionMode — verificar ANTES de qualquer I/O

```python
def process_file(self, file_path: Path) -> str:
    if self._mode == ExecutionMode.AUDIT:
        if self._audit is None:
            self.logger.error("AUDIT mode requer AuditReport injetado no construtor.")
            return "error"
        self._audit.record(step=self.name, action="minha_acao", source=str(file_path))
        return "audit_recorded"
    if self._mode == ExecutionMode.DRY_RUN:
        self.logger.info(f"[DRY] Processaria: {file_path.name}")
        return "dry_run"
    # NORMAL: I/O acontece aqui
    dest_dir.mkdir(parents=True, exist_ok=True)  # mkdir DEPOIS dos guards de modo
    ...
```

### Contagem de estatísticas — usar update_stat(), não _stats diretamente

```python
# ✅ Correto: thread-safe via update_stat()
self.update_stat("processed")        # incrementa em 1
self.update_stat("processed", 10)    # incrementa em 10
stats = self.get_stats()             # retorna cópia do dict

# ❌ Nunca: acesso direto não é thread-safe em run_parallel()
self._stats["processed"] = 1        # pode causar race condition
```

### Métricas e relatórios — feitos pelo Pipeline

Não registre métricas à mão no cli.py nem no painel. `core.pipeline.Pipeline` coleta
`step.last_metrics`, grava `metrics.json` (e o relatório de auditoria) e junta os
CSVs por arquivo em `PipelineResult.reports`. O step só precisa usar
`run_parallel()` ou `begin_files()/record_file()/end_files()`.

### Andamento, tamanhos e relatório por arquivo

`run_parallel()` já publica o andamento (painel + linha no log a cada 10%), soma
tamanhos e grava `<step_id>-<data>.csv` em `paths.output_reports` (só modo NORMAL).

```python
def process_file(self, file_path: Path) -> str:
    ...
    self.note(before=antes, after=depois, detail="h264 → H.265")  # tamanhos em bytes
    return "optimized"

# Step com laço próprio (ex.: step_compress): mesmo resultado
tracker = self.begin_files(len(work))
for item in work:
    tracker.start(str(item))                        # opcional: "agora: …" no painel
    self.record_file(item, "compressed", seconds=s, before=a, after=d)
self.end_files()                                    # resumo + métricas + CSV
```

- Nomes legíveis: chaves gerais em `core/progress.STAT_LABELS`; próprias do step em
  `default_stat_labels` (classe) ou `self.stat_labels.update(...)` no `__init__`.
- Ação real = uma linha INFO por arquivo; pulados não ganham linha (vão no resumo).
- `bytes_before`/`bytes_after` nas stats são bytes, não contagem.

### Escrita atômica

```python
from emupipeline.core.transaction import atomic_write, StagingTransaction

# Um arquivo (se dest_path já existe e é do usuário, o antigo vai para a lixeira):
with atomic_write(dest_path, discard_existing=lambda old: self.discard(old, reason="…")) as tmp:
    tmp.write_bytes(data)

# Múltiplos arquivos (ou substituição de diretório inteiro):
with StagingTransaction(dest_dir) as txn:
    txn.stage_path("output.dat").write_text(content)
    txn.commit()
```

## Armadilhas conhecidas

### Config: `get_config()` nos pontos de entrada, `self.config` nos steps

```python
# ❌ NUNCA no topo de um módulo (leria o banco de configurações na importação)
from emupipeline.core.config import cfg          # nome antigo: DeprecationWarning

# ✅ Step: o Pipeline ativa o RunContext; self.config é o config DESTA execução
class MeuStep(BaseProcessor):
    def __init__(self, ...):
        super().__init__("MeuStep")
        self._quality = self.config.get("webp", "quality", 85)

# ✅ Ponto de entrada (cli, painel, catálogo): dentro da função
from emupipeline.core.config import get_config, reload_config
```

A configuração mora em `settings.db` (`core/settings.py`, D23): cada gravação é uma
versão. `parse(raw, origin)` é a validação única (migra `schema_version`, resolve,
valida, guarda de caminhos) e recusa com `ConfigError` (um `FieldError` por campo).
`load_config()` lê a versão atual; `load_config(path)` lê um arquivo (importação,
testes). `reload_config()` vale só para as próximas execuções.

Campo novo no schema: escreva a descrição embaixo dele (docstring do atributo); a
tela Configurações mostra (`test_config.py::TestDescriptions`).

Testes: use o fixture `config_factory` (grava uma versão no banco do teste;
`EMUPIPELINE_SETTINGS` aponta para um banco por teste, já com um config mínimo); o
conftest chama `reset_config()` entre testes.
(`test_rules.py::test_no_module_level_cfg_import`)

### Imagem: só pelo `core/imaging.py` (ImageMagick)

```python
from emupipeline.core import imaging

imaging.to_webp(src.absolute(), tmp.absolute(), quality=85, parallel=True)
checked = imaging.decode_check(path)        # Verified/Failed; aviso também reprova
info = imaging.identify(path)               # ImageInfo(format, width, height)
```

- `run_magick` aplica `core/magick/policy.xml` (só PNG/JPEG/GIF/BMP/WebP/AVIF;
  nada de URL, MSL, PS, PDF, SVG) e os limites de `imaging.limits`.
- Caminho de arquivo sempre absoluto (`file_arg`); saída com formato explícito
  (`webp:/caminho`). Nenhum texto do usuário vira argumento sem validação.
- Testes de unidade: fixture `fake_magick` (conftest). Real: `tests/integration/
  test_imaging_real.py` (o CI instala a versão fixada).
- Nunca `import PIL` (`test_single_source.py::test_no_pillow_anywhere`); `magick`
  só por `core.imaging` (`::test_magick_only_in_core_imaging`).

### ExecutorType.PROCESS: o step atravessa processos por pickle

`BaseProcessor.__getstate__` deixa de fora travas, tracker, contexto e auditoria;
o `AppConfig` é serializável. PROCESS só é usado no modo NORMAL. Atributo novo que
não serializa (lock, conexão, arquivo aberto) entra em `_NOT_PICKLED`.
(`tests/unit/test_steps/test_convert.py::TestProcessExecutor`)

### Uma pasta por mídia: gravar no lugar (D22)

Imagens (`paths.images`) e vídeos (`paths.videos`) mudam no lugar. Nunca grave numa
pasta de saída nem apague o anterior à mão:

```python
key = done.settings_key({"model": m, "scale": s})       # o que muda o resultado
if self.already_done(file_path, key):                    # não processa duas vezes
    return "already_done"
self.replace_in_place(file_path, dest, write, reason="…")  # grava, guarda o anterior
self.mark_done(dest, key)
```

Nos testes, conteúdos iguais contam como o mesmo arquivo (a chave é o SHA-256):
dê bytes diferentes a cada imagem (`PNG + b"nome"`). `paths.images` no
`config_factory` é `tmp_project/output/images`; a caixa de entrada do step 5 é
`source/images`.

### Painel web: comandos longos rodam como subprocesso

O painel não faz o trabalho de `upscale-bench` nem de `catalog scan` no próprio
processo: `web/command_jobs.py` roda o mesmo comando do terminal e repassa a saída.
Comando novo no painel = um `kind` com os parâmetros validados em `build_command`
(nada do navegador vira argumento sem regra). Imagem na tela: nunca `file://` (a
CSP bloqueia); sirva pelo servidor, dentro de `paths.images` (`triage_view.thumbnail`).

### Painel web: steps não podem pedir input()

O painel roda os steps numa thread, sem terminal. Nenhum step pede confirmação: o que
um step substitui fica em `.emupipeline-original/` (restaurável). Os loggers usam
`propagate=False`; para capturar o log, use `add_global_handler()` de `core/logger.py`.

### Catálogo: nunca escreve nos arquivos do usuário

`emupipeline catalog` só lê ROMs e só grava no `catalog.db`. Ele não usa
`ExecutionMode`; `scan --dry-run` só conta arquivos (sem ler conteúdo nem abrir
o banco). Mudança de schema: aumente `SCHEMA_VERSION` em `catalog/db.py` e
escreva a migração; um banco mais novo que o código é recusado.

### mkdir deve vir DEPOIS dos guards de ExecutionMode

Se `mkdir` for chamado antes do bloco `if AUDIT / DRY_RUN`, ele criará diretórios
vazios no disco mesmo em modos não-destrutivos — violando o contrato do AUDIT mode.

## Ordens de serviço (`docs/work-orders/`)

A OS é escrita em inglês; a primeira seção de cada uma é `## Resumo (pt-BR)`: é o que o
dono lê e aprova (`test_rules.py::test_every_work_order_has_a_portuguese_summary`).

## Adicionando um novo step

1. Crie `src/emupipeline/steps/step_meu_step.py` herdando `BaseProcessor` com `@register`
2. Declare `meta = StepMeta(id=..., menu_number=..., pipeline_order=...)` na classe
3. Implemente `process_file(path) -> str` com guards de ExecutionMode
4. Implemente `run(**kwargs)` chamando `self.scan()` + `self.run_parallel()`
5. Crie `tests/unit/test_steps/test_meu_step.py` com classes por comportamento
6. Verifique o registro: `python -c "from emupipeline.core.registry import autodiscover, get_all_steps; autodiscover(); print(get_all_steps())"`

## Commits (Conventional Commits)

```
feat(step_optimize): adiciona controle de oversubscription de CPU
fix(dat_manager): exclui BIOS de driver DATs quando generate_bios_file=false
test(step_organize): cobre AUDIT mode no _match_and_place
refactor(processor): remove import de cfg no nível de módulo
```

Tipos válidos: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `perf`

## Fluxo: branch → PR → `main` (D26)

- `main` é o ponto estável. Nunca envie direto para ela; trabalhe na branch de
  trabalho e abra um pull request para a `main`. O merge é do dono.
- Tag `v*` cria um GitHub Release público: só por ordem do dono.

## Checklist antes de fazer push

- [ ] `pytest tests/unit/` — zero falhas
- [ ] `pytest --cov-fail-under=75` — cobertura ≥ 75%
- [ ] `.github/scripts/coverage_gates.sh` — metas por arquivo
- [ ] `ruff check src/ tests/` — sem erros
- [ ] `mypy src/emupipeline/` — sem erros de tipo
- [ ] Mudou um módulo de segurança? `.github/scripts/mutation_gate.sh` — zero sobreviventes
