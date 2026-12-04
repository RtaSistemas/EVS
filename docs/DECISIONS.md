# Decisões

Decisões de projeto que o código assume. Cada entrada diz o que foi decidido,
por quê, quando, e o que faria a decisão ser revista. Para mudar uma delas,
edite a entrada (não apague) e cite a ordem de serviço ou o PR.

Origem: ordem de serviço [EVS-WO-001](work-orders/EVS-WO-001.md).

---

## D1. Arquivo descartado vai para a lixeira, no mesmo disco

- **Decisão.** Por padrão (`safety.delete_mode: trash`), todo arquivo que um
  step apaga ou substitui vai para uma lixeira e pode ser restaurado
  (`emupipeline trash restore`). A lixeira fica **no mesmo disco** do arquivo:
  `base_dir/.emupipeline-trash`, depois `XDG_DATA_HOME/emupipeline/trash`,
  depois a raiz do volume, por último a própria pasta do arquivo. Nada é copiado
  para outro disco. `permanent` continua disponível.
- **Por quê.** Os steps destrutivos (Clean, Compress, Optimize, Organize com
  overwrite) apagavam originais de forma irreversível. Mover dentro do mesmo
  disco é instantâneo e não pede espaço livre; copiar para outro disco seria
  lento e falharia no SSD pequeno do Steam Deck.
- **Custo aceito.** O espaço só é liberado ao esvaziar a lixeira
  (`emupipeline trash purge --older-than <dias>`). Todo resumo de execução diz
  isso.
- **Data.** 2026-12.
- **Reabrir se.** Usuários reclamarem de disco cheio mesmo com o aviso; ou o
  sistema ganhar uma lixeira padrão (freedesktop) que funcione em discos
  externos sem cópia.
- **Testes.** `tests/unit/test_trash.py`; `tests/conventions/test_rules.py::test_user_files_are_discarded_only_through_trash`.

## D2. O original só é descartado depois de a saída passar numa verificação que lê o conteúdo

- **Decisão.** Imagens são decodificadas inteiras pelo ImageMagick (qualquer aviso reprova); vídeos passam pelo
  `ffprobe` (stream de vídeo e duração igual à da origem, ±1 s); CHD e RVZ
  passam pelo `verify` da própria ferramenta; CSO/ZSO conferem cabeçalho (ou
  descompressão completa com `verify_level: full`). Saída que não passa: o
  original fica e o step conta erro.
- **Por quê.** "O programa saiu com código 0" e "o arquivo tem mais de N bytes"
  aprovavam saídas vazias ou truncadas, e o original era apagado.
- **Data.** 2026-12.
- **Reabrir se.** Uma ferramenta passar a gravar a saída de forma atômica e
  verificada por conta própria.
- **Testes.** `tests/unit/test_verify.py`; `tests/integration/test_compress_real.py`.

## D3. Para um destino, o melhor match vence

- **Decisão.** O Organize planeja todas as imagens, decide e só então coloca.
  Para cada destino fica um candidato: exato vence aproximado; entre
  aproximados vence a maior nota; empate vai para o caminho de origem em ordem
  alfabética. Um match aproximado nunca substitui um exato nem um arquivo que o
  EmuPipeline não colocou (registro em `.emupipeline-placements.json`).
- **Por quê.** Com várias threads, o resultado dependia de qual imagem chegava
  primeiro, e um match aproximado podia sobrescrever um exato.
- **Data.** 2026-12.
- **Reabrir se.** O Organize passar a aceitar mais de uma imagem por jogo
  (ex.: capa e tela).
- **Testes.** `tests/unit/test_steps/test_organize.py::TestPlanDecidePlace`.

## D4. Ferramentas externas: versão e SHA-256 fixados no manifesto

- **Decisão.** `emupipeline tools install` instala a versão fixada em
  `tools/manifest.py` e confere o SHA-256 dela. A versão mais nova só com
  `--latest`. Sem checksum, a instalação é recusada, a não ser com
  `--allow-unverified` (só no terminal; o painel nunca passa essa opção).
- **Por quê.** "A mais nova" mudava sem aviso entre duas máquinas e não tinha
  como conferir o arquivo baixado.
- **Limite atual.** ffmpeg (BtbN só publica builds contínuos) e igir ainda não
  têm pin. ImageMagick: fixado (AppImage 7.1.2-35 dos releases do GitHub); a
  libwebp embutida tem a seção de código idêntica à do pacote do Ubuntu com a
  correção do CVE-2023-4863 (1.2.2-2ubuntu0.22.04.2), conferido em 2026-12-04. Para o igir, use
  `npm` ou `--allow-unverified`.
- **Data.** 2026-12.
- **Reabrir se.** Essas fontes publicarem versões fixas com checksum.
- **Testes.** `tests/unit/test_tools/test_installer.py::TestPinnedVersions`.

## D5. O config continua em YAML

- **Decisão.** `config.yaml` não vai para o SQLite. O arquivo ganhou
  `schema_version`; versões antigas são convertidas só em memória e versões mais
  novas que o programa são recusadas.
- **Por quê.** O config é o que o usuário decide: escrito à mão, comentado,
  diferente em cada máquina e necessário antes de saber onde fica qualquer
  banco. Um banco não aceita comentários nem é editado num editor de texto.
- **Data.** 2026-12.
- **Reabrir se.** O painel passar a ser o único jeito de configurar o programa.
- **Testes.** `tests/unit/test_config.py::TestSchemaVersion`.

## D6. Estado gerado pelo programa: SQLite nesta máquina; JSON ao lado dos arquivos que viajam

- **Decisão.** O que o programa gera e só vale nesta máquina vai para SQLite
  (`sqlite3` da biblioteca padrão): cache de DAT (`.cache/dat-cache.db`) e
  índice das lixeiras (`.emupipeline/state.db`). O que precisa acompanhar os
  arquivos do usuário fica ao lado deles em JSON: manifesto da lixeira
  (`manifest.jsonl`) e registro das imagens colocadas
  (`.emupipeline-placements.json`). O `catalog.db` mantém seu papel
  (inventário, copiado entre máquinas). Nada usa `pickle`.
- **Por quê.** Um HD externo levado para outra máquina precisa levar junto o
  que permite restaurar os arquivos dele. Arquivos soltos de estado local
  (pickle, gzip JSON) eram lentos de validar e `pickle` executa código ao ler.
- **Data.** 2026-12.
- **Reabrir se.** O estado local precisar ser compartilhado entre máquinas.
- **Testes.** `tests/conventions/test_rules.py::test_no_pickle_in_the_package`; `tests/unit/test_dat_manager.py`.

## D13. Uma ferramenta por função, sem fallback

- **Decisão.** Para cada função do projeto, um especialista. Nenhuma segunda ferramenta para a mesma função e nenhum caminho alternativo quando o especialista falta: o step para e diz como instalar. "Dois formatos, dois especialistas" (chdman para CHD, maxcso para CSO) não é duplicidade.
- **Por quê.** Definição do dono (EVS-WO-003): o melhor e mais otimizado para cada tarefa. Um fallback faz um trabalho pior sem avisar direito e dobra o que precisa ser testado.
- **Data.** 2026-12.
- **Reabrir se.** Uma função precisar de duas ferramentas para entradas diferentes que nenhuma cobre sozinha (aí são duas funções).
- **Testes.** `tests/conventions/test_single_source.py`.

## D14. Uma implementação por função

- **Decisão.** Hash de arquivo (`core/hashing.py`), execução de programa (`core/exec.py`), tamanho legível (`core/progress.human_size`), busca de programa (`tools/locate.py`) existem num lugar só.
- **Por quê.** Havia 5 cópias do SHA-256, 3 da formatação de tamanho e 9 chamadas diretas de `subprocess`, cada uma com seu timeout e seu tratamento de erro.
- **Data.** 2026-12.
- **Testes.** `tests/conventions/test_single_source.py`.

## D15. Todo teste nasce vermelho

- **Decisão.** Um teste novo ou reescrito é rodado antes da mudança e precisa falhar pelo motivo que descreve. O commit registra a falha. Ao reescrever um teste existente, planta-se o defeito no código para provar que ele é pego.
- **Por quê.** Um teste que nunca falhou não prova nada. Exemplo real: ao trocar o `Popen` do ffmpeg pelo `core.exec`, o teste "código de saída diferente de zero vira erro" continuou passando, mas por outro motivo (a saída vazia), não pelo código de saída.
- **Data.** 2026-12.
- **Testes.** Teste de mutação nos módulos de segurança (EVS-WO-003 T15).

## D16. Frontend ES-DE: o que ele já faz e o que ele aceita (estudo T12/T13)

- **Fatos (com fonte).**
  - Imagens aceitas: só `.jpg`, `.png` e `.webp` (WebP desde a 3.4.0, 2025-11). AVIF e JPEG XL não aparecem na documentação. Extensão em minúsculas. ([USERGUIDE, "Manually copying game media files"](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md), [CHANGELOG 3.4.0](https://gitlab.com/es-de/emulationstation-de/-/blob/master/CHANGELOG.md))
  - Miximage: o ES-DE tem gerador **offline** próprio ("Offline generator"), que compõe screenshot, marquee, capa e mídia física em 640x480, 1280x960 (recomendado) ou 1920x1440, em PNG ou WebP, para a coleção inteira, sem scraper. Precisa de um screenshot por jogo. ([USERGUIDE, "Miximage settings"](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md), [FAQ](https://gitlab.com/es-de/emulationstation-de/-/blob/master/FAQ.md))
  - Pastas ocultas: `ShowHiddenFiles` vem **ligado** por padrão (`mBoolMap["ShowHiddenFiles"] = {true, true};` em [`es-core/src/Settings.cpp`](https://gitlab.com/es-de/emulationstation-de/-/blob/master/es-core/src/Settings.cpp)); só com ele desligado `populateFolder()` pula nomes com ponto ([`es-app/src/SystemData.cpp`](https://gitlab.com/es-de/emulationstation-de/-/blob/master/es-app/src/SystemData.cpp)).
  - Pastas de mídia por sistema: 3dboxes, backcovers, covers, custom, fanart, manuals, marquees, miximages, physicalmedia, screenshots, titlescreens, videos. Nenhum limite de resolução documentado.
- **Decisão.**
  - **Sem saída AVIF**: o frontend não lê. Saída de imagem: WebP (conversão) e PNG quando há transparência (normalizar logo).
  - **Sem step de composição (miximage)**: o especialista já existe e é o próprio ES-DE (D13). O EmuPipeline entrega as peças limpas (`image_normalize`) e o ES-DE compõe.
  - **Pasta oculta não esconde nada no ES-DE padrão.** Uma pasta `.emupipeline-*` dentro da pasta de ROMs aparece no frontend se tiver arquivos com extensão de jogo. Por isso a lixeira não deve ficar dentro da árvore de ROMs quando há alternativa (raiz do volume ou `base_dir`); o último recurso da lixeira (pasta do próprio arquivo) e a ideia de `.emupipeline-original` ao lado das ROMs ficam com o dono decidir (pendente da WO-002).
- **Data.** 2026-12.
- **Reabrir se.** O ES-DE passar a ler AVIF/JPEG XL, ou mudar o padrão de `ShowHiddenFiles`.
- **Testes.** `tests/unit/test_steps/test_normalize.py` (logo em PNG); `tests/integration/test_presets_real.py::test_normalize_logo_comes_out_trimmed_with_alpha`.

## D17. Título aproximado: fica o `difflib` (medido, T14)

- **Medição.** `scripts/bench_fuzzy.py` sobre o `-listxml` do MAME 0.283 (23.347 títulos). A calibração tem 1.822 nomes estragados de propósito (erro de digitação, "II"→"2", sem subtítulo, sem "the", palavra a mais), gerados do próprio DAT com semente fixa; o rótulo é o título original. Limiar 0,80.

  | Avaliador | Acerto | Sem resposta | Mediana por busca |
  |---|---|---|---|
  | `difflib` (atual: pré-filtro por bigramas + `SequenceMatcher`) | 1586 (87,0%) | 183 | 24,4 ms |
  | `rapidfuzz.fuzz.ratio` no mesmo pré-filtro | 1587 (87,1%) | 182 | 23,5 ms |
  | `rapidfuzz.process.extractOne` sem pré-filtro | 1626 (89,2%) | 134 | 2,2 ms |

- **Decisão.** Fica o `difflib`; `rapidfuzz` não entra.
  - Só a nota trocada: classifica igual (1 caso diferente em 1.822), mas o tempo quase não muda, porque quem pesa é o pré-filtro em Python. Uma dependência compilada nova por ~4% não se paga.
  - `extractOne`: 11× mais rápido e +2,2 pontos de acerto, mas **não classifica igual**. Ganha 49 casos e perde 9 que o `difflib` acertava, quase todos de máquinas irmãs com número parecido (`dendy classic ii` → `dendy classic 1`, `atari 800xl rev` → `atari 800xe`, `hidden catch iii` → `hidden catch 2`). No organize, isso dá ao arquivo o nome de outro jogo. A regra da WO-003 T14 só permitia trocar sem perder classificação.
- **Data.** 2026-12.
- **Reabrir se.** O tempo do organize virar problema (24 ms por arquivo sem match exato), ou uma nota que trate números como tokens fechar as 9 perdas. Rode o script de novo e compare.
- **Testes.** `tests/unit/test_dat_manager.py` (busca aproximada).

---

## Valores fixados

| Valor | Onde | Por quê | Reabrir se |
|---|---|---|---|
| `images.fuzzy_threshold: 0.80` | config, `step_organize` | Abaixo disso os falsos positivos crescem rápido nos DATs de arcade (nomes curtos e parecidos). Acima, perde variações de pontuação e região. | Houver um conjunto de teste rotulado que mostre outro ponto melhor. |
| `MIN_WEBP_BYTES = 50` | `core/utils.py` | Só um filtro barato contra arquivo vazio. A garantia de verdade é a decodificação (D2). | Nunca isoladamente: o tamanho não prova nada sobre o conteúdo. |
| `compress.verify_level: basic` | config, `step_compress` | `chdman`/`dolphin-tool verify` já leem tudo. Para CSO/ZSO, `full` descomprime o jogo inteiro (lento, pede espaço). | `maxcso` ganhar um `verify` próprio. |
| Disjuntor: 10 erros seguidos, ou 20% dos tentados com pelo menos 3 erros | `safety.breaker`, `core/progress.BreakerLimits` | Um codec ausente ou binário errado faz todo arquivo falhar; parar cedo evita horas de erros iguais. Pulados não contam. Ajuste por step em `safety.breaker.steps`. | Um step legítimo tiver taxa de erro alta por natureza. |
