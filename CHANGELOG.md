# Changelog

Todas as mudanças notáveis deste projeto são documentadas aqui.

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/).
Versionamento segue [Semantic Versioning](https://semver.org/lang/pt-BR/).

---

## [Não lançado]

### ✨ Adicionado

- **Instalador de ferramentas** (`emupipeline tools check | install | update | remove | doctor`): baixa a versão mais nova de ffmpeg/ffprobe, igir, chdman, dolphin-tool, maxcso, 7-Zip, ImageMagick 7 (AppImage extraído, sem FUSE), waifu2x e Real-ESRGAN; confere checksum (SHA-256/SHA-512) quando a fonte publica; instala em `/opt/emupipeline/tools/<ferramenta>/<versão>` com link `current` e links em `/usr/local/bin` (ou `~/.local` no SteamOS); nunca substitui arquivo que não criou; mantém a versão anterior; reconhece instalações manuais em `/opt/<ferramenta>`.
- **Tela de Ferramentas no painel**: situação de cada ferramenta, escolha do destino, plano de instalação para conferir, progresso ao vivo, remoção; senha de administrador pelo `pkexec`. Steps com ferramenta faltando ganham a etiqueta "falta X", e o painel oferece "Instalar agora" antes de executar.
- `python -m emupipeline` funciona como o comando `emupipeline`.

- **Executor único** (`core/pipeline.py`): terminal, menu e painel web rodam steps pelo mesmo código. `--pipeline` e `--step` agora saem com código 1 quando algum step falha.
- **Registro de ferramentas** (`tools/manifest.py`, `tools/locate.py`): um lugar só diz onde está cada programa externo (config → instalação gerenciada → `/opt/<ferramenta>` → PATH). O verificador de ambiente passa a conhecer 11 ferramentas (antes 3) e reconhece instalações feitas por scripts em `/opt`.
- **Contexto de execução** (`core/context.py`): `--threads` vale só para a execução, sem alterar o config global.

- **Control Center (painel web)** — `emupipeline --web` abre uma interface no navegador, no estilo do box3d: escolha de steps, modo (simular, auditar, executar), andamento ao vivo por Server-Sent Events, log filtrável, verificação de ferramentas e lista de relatórios. Opções `--host`, `--port` e `--no-browser`. Extra novo: `pip install "emupipeline[web]"` (FastAPI + uvicorn).
- Execução real pede confirmação; o step "Limpar originais" só roda depois de digitar `DELETAR` no painel.
- Um step que grava `ERROR` no log aparece como erro no painel (antes só exceções e o contador `error` contavam).
- `OriginalCleaner(confirmed=True)` — confirmação vinda do chamador, sem terminal.
- `ConfigLoader.path` — caminho do config.yaml carregado.
- `add_global_handler()` / `remove_global_handler()` em `core/logger.py` — liga um handler a todos os loggers do pipeline.

- **Catálogo de ROMs entre dispositivos** (`emupipeline catalog`) — fases 1 e 2:
  - `import-dat`: importa DATs Logiqx (No-Intro, Redump, FBNeo) e MAME `-listxml` para um SQLite; vários DATs ao mesmo tempo; nova versão de um DAT substitui a anterior.
  - `scan`: varre a pasta de ROMs de um dispositivo e identifica cada arquivo pelo conteúdo: zip e 7z pelo índice (sem descompactar), CHD pelo SHA1 do cabeçalho, ROM crua por CRC32+SHA1, RVZ/CSO/etc. por impressão digital rápida. Varredura incremental (arquivo sem mudança não é relido), reconhece o disco pelo UUID, acha `Emulation/roms` sozinho, liga trilhas aos `.cue`/`.gdi`/`.m3u`, normaliza nomes de pasta de sistema (PS1 → psx).
  - `devices` e `status`: o que cada dispositivo tem e quanto os DATs identificam.
  - Config: `paths.catalog_db` e seção `catalog` (`full_hash_max_mb`, `system_aliases`, `ignore_dirs`, `ignore_extensions`).
- **`core/dat_parser.py`** — leitor de DAT em streaming, com tamanho, CRC32, SHA1 e MD5 de cada `<rom>` e `<disk>`.
- **`DatMaster`** usa o novo leitor (menos memória em DATs grandes), guarda os arquivos de cada jogo em `GameInfo.roms` e ganha `find_by_hash()`. `CACHE_VERSION` passou para 5.1 (o cache é refeito uma vez).

### 🐛 Corrigido

- Registro de steps: importar um step direto (ex.: em testes) impedia a descoberta dos outros; o pipeline podia sair incompleto.
- Menu (opção 99) e `--pipeline` agora tratam como erro um step que grava ERROR no log (ex.: igir ausente), como o painel já fazia.
- CI: lint (ruff), formatação e tipos (mypy estrito) passam; antes estavam reprovados.

### 🗑️ Removido

- **TUI em Textual** (`emupipeline --tui`, `emupipeline-tui`, extra `[tui]`). A opção `--tui` agora só avisa para usar `--web`.

---

## [5.0.0] — 2026-02

### ✨ Adicionado

- **Empacotamento formal** (`pyproject.toml`) com entry point `emupipeline` instalável via pip
- **Validação de config com Pydantic v2** — erros de tipo/range reportados na inicialização com mensagens amigáveis ao usuário; fallback para validação manual quando Pydantic não está instalado
- **EnvironmentChecker** — verificação de dependências externas com fail-fast antes do pipeline iniciar (ffmpeg, ffprobe, igir, magick, waifu2x, realesrgan)
- **ExecutionMode enum** — três modos distintos: `NORMAL`, `DRY_RUN`, `AUDIT`
- **AuditReport** — coleta thread-safe de todas as operações planejadas em modo AUDIT; exporta JSON e HTML
- **StagingTransaction e `atomic_write`** — toda escrita vai para diretório staging; commit atômico via `rename()` no mesmo filesystem; rollback automático em exceção
- **StepRegistry com autodiscover** — steps registrados via decorator `@register`; plugins externos via `entry_points`
- **StepMeta / StepProtocol** — interface formal com `id`, `menu_number`, `group`, `pipeline_order`
- **MetricsCollector** — métricas por step: duração, throughput (arq/s), taxa de compressão (bytes_in/bytes_out)
- **JsonFormatter** — logging estruturado JSON opcional (`global.structured_logging: true`)
- **ProcessPoolExecutor para WebPConverter** — paralelismo real de CPU contornando o GIL
- **step_clean.py** — `OriginalCleaner` separado de `WebPConverter` (responsabilidade única; sempre pede confirmação explícita)
- **Modo dry-run via injeção** de `ExecutionMode` no construtor (substitui monkey-patch de variável de classe)
- **Controle de oversubscription** — `VideoOptimizer` usa `threads // 2` para não competir com processos ffmpeg
- **Cache com SHA-256 híbrido** — primeiros 512KB + últimos 64KB + mtime + tamanho; inclui `CACHE_VERSION` para invalidação por schema
- **Suite de testes** — 300+ assertivas em testes unitários e de integração; cobertura mínima configurada em 75%
- **CI/CD GitHub Actions** — lint (ruff), type check (mypy), testes Python 3.10/3.11/3.12, build e publicação automática no PyPI
- **pre-commit hooks** — ruff, mypy, bandit, verificações de segurança
- **Menu dinâmico** gerado automaticamente a partir do registry de steps
- `src-layout` — separação clara entre código de distribuição e de desenvolvimento

### 🔧 Alterado

- `main.py` substituído por `cli.py` com entry point formal
- `BaseProcessor.dry_run` removido como variável de classe; substituído por `mode: ExecutionMode` injetado via construtor
- `ConfigLoader` agora usa `ConfigSchema` (Pydantic) internamente; a interface pública `.get()` permanece compatível
- `DatMaster._dat_hash()` → `_dat_fingerprint()` com SHA-256 híbrido (era MD5 de 64KB)
- `step_convert.py` — `delete_original` removido; deleção movida para `step_clean.py`
- `VideoOptimizer` usa `atomic_write` em vez de rename direto
- Estrutura de pastas migrada para `src/emupipeline/` (src-layout)
- Symlinks criados por `ImageOrganizer` são sempre relativos

### 🐛 Corrigido

- **Race condition** em dry-run: monkey-patch de variável de classe afetava todas as instâncias em ambiente multi-thread
- **Zombies de ffmpeg**: processos orphaned em timeout agora recebem SIGKILL via `os.killpg`
- **Corrupção parcial**: falha no meio de `step_optimize` agora nunca deixa arquivo corrompido no destino
- **Cache stale**: MD5 de 64KB não detectava mudanças no meio/fim do DAT; SHA-256 híbrido resolve
- **Pickle com schema desatualizado**: `CACHE_VERSION` invalida cache quando `GameInfo` muda
- **Oversubscription de CPU**: VideoOptimizer limitava workers Python sem considerar os processos ffmpeg filhos

### ❌ Removido

- `main.py` (substituído por `cli.py`)
- `lib_emudeck/` e `lib_core/` (foram removidos na v4; confirmado ausente na v5)
- `delete_original` de `WebPConverter` (movido para `OriginalCleaner`)

---

## [4.0.0] — 2026-01

### ✨ Adicionado

- Consolidação dos dois projetos paralelos (`lib_emudeck/` + `EmuPipeline/`) em estrutura única
- `BaseProcessor` com lock em stats (`threading.Lock`) — eliminadas race conditions
- Índice de bi-gramas no `DatMaster` para fuzzy search O(k) (era O(n·m))
- `GameInfo` com `__slots__` — eficiência de memória para 50k+ objetos
- Lazy loading de steps em `main.py` — falha de dependência isolada por step
- Symlinks relativos em `step_organize` — sobrevivem a movimentação de pastas
- Cache Pickle com validação por MD5 de 64KB
- Dry-run global via flag `--dry-run`
- `step_ports.py` — launchers `.desktop` para Linux e Windows (Wine)
- `step_clean.py` — separação de deleção de originais

### 🔧 Alterado

- `normalize_string()` consolidada em `dat_manager.py` (era duplicada em 3 lugares)
- `ConfigLoader` unificado (era dois com lógicas incompatíveis)
- `resolve_driver()` e `sanitize_driver_name()` mescladas

### 🐛 Corrigido

- Zombie processes de ffmpeg em timeout
- File handle leak em `Image.open()` sem context manager
- Temp files `.mp4` persistindo após falha (atomic rename)
- WebP gerado com tamanho suspeito não apagava o original
- Symlinks absolutos quebravam com movimentação de projeto

---

## [3.x] — Histórico anterior

Versões 3.x e anteriores não foram formalmente documentadas.
O histórico de commits do repositório git é a referência primária.
