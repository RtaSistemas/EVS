# Decisões

Decisões de projeto que o código assume. Cada entrada diz o que foi decidido,
por quê, quando, e o que faria a decisão ser revista. Para mudar uma delas,
edite a entrada (não apague) e cite a ordem de serviço ou o PR.

Origem: ordem de serviço [EVS-WO-001](work-orders/EVS-WO-001.md).

---

## D1. Arquivo descartado vai para a lixeira, no mesmo disco

> **Lugar substituído pela D21** (pasta de originais ao lado do arquivo). O resto vale.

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

## D5. O config continua em YAML — **substituída pela D23**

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

## D7. ImageMagick é o único motor de imagem

- **Decisão.** Toda operação de imagem (converter, decodificar para conferir, medir, filtrar, redimensionar, recortar) passa por `core/imaging.py`, que chama o ImageMagick 7 fixado (AppImage `7.1.2-35`, SHA-256 no manifesto). O Pillow saiu do produto e dos testes. Substitui a D7 da WO-002, que mantinha o Pillow na conversão.
- **Por quê.** É o conjunto mais completo: gestão de cor (lcms), processamento em 16 bits HDRI, comparação perceptual, deskew, trim com tolerância, denoise, AVIF. O Pillow cobre uma parte. Uma ferramenta por função (D13).
- **Evidência.** O AppImage roda sem FUSE quando extraído; o `libwebp` embutido diz `1.2.2`, mas a seção `.text` é idêntica à do Ubuntu `1.2.2-2ubuntu0.22.04.2`, que tem a correção da CVE-2023-4863 (conferido no T4). Achado no T4: um JPEG truncado só gera **aviso** e sai com código 0, mesmo com `-regard-warnings`; por isso `decode_check` reprova qualquer texto no stderr.
- **Data.** 2026-12.
- **Reabrir se.** For preciso JPEG XL (o AppImage não traz).
- **Testes.** `tests/conventions/test_single_source.py::test_no_pillow_anywhere`, `::test_magick_only_in_core_imaging`; `tests/integration/test_imaging_real.py`.

## D8. Preset é uma lista fechada de operações validadas

- **Decisão.** Um preset (embutido ou do config) é uma lista de operações de um registro fechado (`core/presets.py`), cada uma com parâmetros tipados e com faixa. É o código que monta os argumentos do `magick`; nenhum texto do usuário chega a ele. Todo `magick` roda com `core/magick/policy.xml` (só PNG, JPEG, GIF, BMP, WebP, HEIC/AVIF; nada de URL, MSL, MVG, PS, PDF, SVG, TXT; `@arquivo` negado) e com os limites de `imaging.limits`.
- **Por quê.** O ImageMagick lê scripts e URLs; um argumento livre vindo do config abriria essa porta.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_presets.py::TestNoUserStringReachesMagick` (todas as operações em todos os limites); `tests/integration/test_imaging_real.py` (política nega MSL/URL).

## D9. Saída de imagem vai para outra pasta; a original não muda

> **Substituída pela D22** (uma pasta por mídia, trabalho no lugar).

- **Decisão.** `image_presets` e `image_normalize` gravam numa pasta separada, com a mesma árvore. Substituir a original é opção (`imaging.apply.replace_source: true`), e aí a nova versão é decodificada inteira antes e a antiga vai para a lixeira (D1, D2).
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_steps/test_presets.py`, `tests/unit/test_steps/test_normalize.py`.

## D10. Medidas de imagem ficam em cache no `state.db`

- **Decisão.** A triagem guarda as medidas (`image_measures`) pela chave SHA-256 do conteúdo **e** versão do ImageMagick. Arquivo mudado é medido de novo; arquivo movido, não; ImageMagick novo mede tudo de novo.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_triage.py::TestStep::test_second_run_uses_the_cache`, `::test_changed_file_is_measured_again`.

## D11. A triagem só relata

- **Decisão.** `image_triage` nunca apaga, move ou esconde imagem: gera `triagem-<data>.csv` e `.html` e o usuário decide. A única ação automática que usa a triagem é a rota do upscale (`upscale.route`, ligada por padrão desde a EVS-WO-004): pula vazia e grande, amplia pixel art por vizinho mais próximo.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_triage.py::TestStep::test_images_are_never_changed`.

## D12. Limites da triagem: valores do config, medidos

- **Decisão.** Cada limite é uma chave de `imaging.triage`. Padrões:

  | Chave | Padrão | Classe |
  |---|---|---|
  | `min_long_side` | 640 | `small` abaixo (só no relatório; o upscale usa `upscale.max_long_side`, D29) |
  | `blank_stddev` | 0,02 | `blank` abaixo (desvio do brilho) |
  | `blur_detail` | 0,45 | `blurry` abaixo (detalhe fino ÷ detalhe médio) |
  | `pixel_art_max_colors` | 256 | `pixel_art`: poucas cores **e** contornos sem meio-tom |
  | `dhash_distance` | 6 | candidatas a duplicata; quem decide é a comparação dos pixels (16x16) |

- **Como foi medido.** Conjunto sintético gerado na hora pelo próprio teste (nada de arte de jogo no repositório), cada imagem com a classe esperada. Nitidez = RMSE entre a imagem (cinza, até 512 px) e ela mesma borrada `0x2`. A primeira tentativa (variância do Laplaciano no build HDRI) deu valores sem sentido e foi descartada.
- **Data.** 2026-12.
- **Refeito em 2027-01-01** com as artes do box3d: a nitidez antiga (um valor absoluto) deixava passar capas borradas; foto em cinza e PNG de 256 cores saíam como pixel art; 64 moldes transparentes formavam um grupo de duplicadas. Nitidez agora = RMSE do borrão `0x1` ÷ RMSE do borrão `0x2`, que não depende do contraste. Números em `docs/EVIDENCE.md`, step 15.
- **Reabrir se.** Imagens reais caírem na classe errada: acrescente o caso ao conjunto e ajuste.
- **Testes.** `tests/integration/test_triage_real.py::test_calibration_set`.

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
- **Testes.** Teste de mutação (`mutmut`) nos oito módulos de segurança, meta de zero sobreviventes: `.github/scripts/mutation_gate.sh`, job `.github/workflows/mutation.yml`. Na primeira rodada (T15) sobreviviam 370 de 1.231 mutantes, em módulos com 100% de cobertura de linha; três eram defeitos reais (ver CHANGELOG).

## D16. Frontend ES-DE: o que ele já faz e o que ele aceita (estudo T12/T13)

- **Fatos (com fonte).**
  - Imagens aceitas: só `.jpg`, `.png` e `.webp` (WebP desde a 3.4.0, 2025-11). AVIF e JPEG XL não aparecem na documentação. Extensão em minúsculas. ([USERGUIDE, "Manually copying game media files"](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md), [CHANGELOG 3.4.0](https://gitlab.com/es-de/emulationstation-de/-/blob/master/CHANGELOG.md))
  - Miximage: o ES-DE tem gerador **offline** próprio ("Offline generator"), que compõe screenshot, marquee, capa e mídia física em 640x480, 1280x960 (recomendado) ou 1920x1440, em PNG ou WebP, para a coleção inteira, sem scraper. Precisa de um screenshot por jogo. ([USERGUIDE, "Miximage settings"](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md), [FAQ](https://gitlab.com/es-de/emulationstation-de/-/blob/master/FAQ.md))
  - Pastas ocultas: `ShowHiddenFiles` vem **ligado** por padrão (`mBoolMap["ShowHiddenFiles"] = {true, true};` em [`es-core/src/Settings.cpp`](https://gitlab.com/es-de/emulationstation-de/-/blob/master/es-core/src/Settings.cpp)); só com ele desligado `populateFolder()` pula nomes com ponto ([`es-app/src/SystemData.cpp`](https://gitlab.com/es-de/emulationstation-de/-/blob/master/es-app/src/SystemData.cpp)).
  - Pastas de mídia por sistema: 3dboxes, backcovers, covers, custom, fanart, manuals, marquees, miximages, physicalmedia, screenshots, titlescreens, videos. Nenhum limite de resolução documentado.
- **Decisão.**
  - **Sem saída AVIF**: o frontend não lê. Saída de imagem: WebP (conversão) e PNG para logo que vem de JPEG, BMP ou GIF. Um logo em WebP fica em WebP, que também guarda transparência. O que já está no tamanho não é regravado (step 16, 2027-01-01).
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

## D18. Um upscaler: `upscayl-bin` com modelos fixados

- **Decisão.** O upscale neural usa só o `upscayl-bin` `20240601-103425` (fork mantido do `realesrgan-ncnn-vulkan`), SHA-256 no manifesto, com a pasta `models/` do Real-ESRGAN `20220424` (também fixada) instalada junto. `upscale.model` escolhe o modelo; `upscale.models_dir` aceita modelos NCNN do usuário. waifu2x e o binário original do Real-ESRGAN saíram; Real-CUGAN não entra (seria um segundo runtime para a mesma função).
- **Por quê.** Um binário roda qualquer modelo NCNN da família ESRGAN; NCNN usa Vulkan, que funciona em AMD pelo Mesa RADV (BC-250, Steam Deck). Modelos em PyTorch (DAT, HAT, SwinIR) pedem ROCm, que não suporta esses chips.
- **Evidência (T6).** O binário mente no código de saída: modelo desconhecido → código 0, "success" e saída lixo; entrada ruim → código 0 e nenhum arquivo. Por isso o step confere o modelo (linha mágica NCNN `7767517`) antes e decodifica a saída depois. Sem GPU → código 255. Roda no lavapipe (Vulkan em CPU), que é como o CI testa.
- **Benchmark (máquina do CI).** `realesrgan-x4plus`: 4,66 s, RMSE 0,0487; `realesr-animevideov3-x2`: 0,94 s, RMSE 0,0580. Na máquina do dono: `emupipeline upscale-bench`.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_steps/test_upscale.py`; `tests/integration/test_upscale_real.py`.

## D19. Pixel art cresce por vizinho mais próximo, não por rede neural

- **Decisão.** Com `upscale.route: true`, imagem que a triagem chama de `pixel_art` é ampliada pelo ImageMagick (`-filter point -scale`), nunca pelo modelo.
- **Por quê.** Ampliar pixel art é redimensionar por inteiro; um modelo neural borra o sprite e inventa cores.
- **Data.** 2026-12.
- **Testes.** `tests/integration/test_upscale_real.py` (sprite 32 px → 128 px com exatamente as mesmas 3 cores).

## D20. Restauração: presets escolhidos pelo erro medido (T12)

- **Decisão.** Os presets `scan_antigo`, `capa_desbotada` e `jpeg_ruim` usam contraste **por canal** (`contrast_stretch` com `per_channel`) e `despeckle` (até 2027-01-01, mediana 3x3: com arte real ela apagava detalhe e piorava um JPEG comum; números em `docs/EVIDENCE.md`, step 13). White-balance, auto-level conjunto, wavelet e deskew saíram deles.
- **Evidência.** Erro RMSE contra a imagem limpa, em imagens estragadas de propósito:

  | Preset | Estrago | Sem nada | Preset antigo | Preset novo |
  |---|---|---|---|---|
  | `capa_desbotada` | amarelada, sem contraste | 0,088 | 0,117 | 0,003 |
  | `jpeg_ruim` | ruído gaussiano | 0,044 | 0,047 | 0,020 |
  | `jpeg_ruim` | JPEG qualidade 8 | 0,040 | 0,045 | 0,036 |
  | `scan_antigo` | desbotado + ruído | 0,110 | 0,124 | 0,059 |

  Os presets antigos **pioravam** todas. O deskew gira ~0,2° uma imagem reta e aumenta a tela; quem tem scan torto acrescenta `deskew` num preset próprio.
- **Data.** 2026-12.
- **Testes.** `tests/integration/test_presets_real.py::test_restoration_gets_closer_to_the_clean_image`.

## D21. Originais ficam ao lado do arquivo, em `.emupipeline-original/`

- **Decisão (dono, EVS-WO-004).** Todo arquivo descartado ou substituído vai para `<pasta do arquivo>/.emupipeline-original/<run_id>/files/<nome>`. A pasta ganha um `noload.txt` vazio. Substitui a ordem de candidatos da D1 (base_dir, XDG, raiz do volume). Execuções antigas continuam listáveis, restauráveis e apagáveis.
- **Por quê.** Mais simples de entender e de achar: o original está ao lado do arquivo. Mesma pasta = mesmo disco, sem caso especial para HD externo ou cartão SD.
- **Condições que isso exigiu.**
  - O ES-DE mostra pasta oculta por padrão (D16); o `noload.txt` faz o ES-DE (≥ 3.1.0) não carregar a pasta.
  - Nenhuma varredura pode entrar na pasta: todas passam por `core.paths.walk_files`, que pula nomes ocultos abaixo da raiz (antes, 11 varreduras soltas entravam e o Compress comprimiria o original guardado de novo).
- **Custo aceito.** Uma pasta `.emupipeline-original` por pasta que teve descarte; o espaço só volta com `emupipeline trash purge`, que também remove a pasta vazia.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_trash.py::TestOriginalsFolder`; `tests/conventions/test_single_source.py::test_recursive_walk_only_in_core_paths`; os testes `test_kept_original*` de cada step.

## D22. Uma pasta por mídia; imagens e vídeos mudam no lugar

- **Decisão (dono, EVS-WO-005).** `paths.images` (a `downloaded_media` do ES-DE) e `paths.videos` são as únicas pastas de imagem e de vídeo. Converter, ampliar, presets, normalizar e otimizar vídeos gravam **no lugar**; o anterior vai para `.emupipeline-original/` (D21). Exceção: organizar imagens lê `paths.images_inbox` e coloca em `paths.images`. O step 14 (limpar originais) saiu: o converter guarda o PNG sozinho. ROMs não mudam.
- **Por quê.** Com o original guardado ao lado (D21), uma pasta de saída separada não protege mais nada: só duplica arquivos, esconde o resultado do ES-DE e abre erro de configuração (o dono teve um: a saída do upscale continha a entrada e tudo era ignorado).
- **Condições que isso exigiu.**
  - Não processar duas vezes: `core/done.py` registra, por step, o SHA-256 do que foi produzido e a chave das configurações; o mesmo conteúdo com as mesmas configurações é pulado (sem isso, cada execução ampliaria de novo: 2× → 4× → 8×).
  - Uma implementação para gravar no lugar: `BaseProcessor.replace_in_place` (grava, confere, guarda o anterior).
  - Leitura configurável: `scan.recursive` e `scan.max_depth`.
- **Custo aceito.** Normalizar deixa a biblioteca no tamanho de um aparelho; trocar de aparelho pede restaurar antes. O espaço dos originais só volta com `emupipeline trash purge`.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_done.py`; `tests/unit/test_processor.py::TestInPlace`; `TestNotTwice` em `test_upscale.py`, `test_presets.py`, `test_normalize.py`; `tests/unit/test_steps/test_convert.py::TestInPlace`; `tests/unit/test_config.py::TestOneFolderPerMedia`.

## D23. A configuração mora num banco com histórico, editada no painel (substitui a D5)

- **Decisão (dono, EVS-WO-006).** A configuração sai do `config.yaml` e vai para `~/.config/emupipeline/settings.db` (`EMUPIPELINE_SETTINGS` aponta para outro). O painel tem uma tela Configurações gerada do schema; o terminal tem `emupipeline config show|get|set|unset|history|restore|import|export`. Cada gravação é uma versão; restaurar grava a antiga como nova. `--config` saiu.
- **Por quê.** A D5 dizia "reabrir se o painel passar a ser o jeito de configurar". O dono pediu exatamente isso: configurar pela tela, sem editar arquivo. O que a D5 protegia continua: a explicação de cada campo agora está no schema (a tela mostra), e o histórico substitui o "comentar a linha antiga".
- **Condições.**
  - Uma validação só: o painel, o terminal e o carregamento passam por `core.config.parse` (schema + guardas de caminho). Nada inválido é gravado; a recusa vem campo a campo, em português.
  - Gravar durante uma execução muda só as próximas (`RunContext`).
  - Duas abas: quem grava diz a versão que leu; se outra veio antes, a gravação é recusada (409).
  - Migração: com o banco vazio, um `config.yaml` antigo (`EMUPIPELINE_CONFIG` ou `./config.yaml`) é importado uma vez e fica intocado; depois é ignorado, com aviso no log.
  - Outra máquina ou cópia de segurança: `config export` / `config import` (JSON).
- **Custo aceito.** Não dá mais para comentar uma linha no arquivo; o motivo de cada escolha fica no histórico (quem gravou e quando). O `config.yaml.example` saiu.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_settings.py`; `tests/unit/test_config.py::TestLegacyFile`, `::TestDescriptions`, `::TestRefusalInPortuguese`; `tests/unit/test_config_cli.py`; `tests/unit/test_web_server.py::TestSettings`; `tests/e2e/test_panel_browser.py::test_settings_screen_refuses_saves_and_shows_history`.

## D24. O painel mostra o que o terminal faz, sem lógica própria

- **Decisão (dono, EVS-WO-007).** Tudo que o terminal faz pode ser feito no painel: originais (listar, restaurar, apagar), `--reverify`, benchmark do upscale, triagem com miniaturas e catálogo. O painel não tem lógica própria: chama o mesmo código (`core.trash`) ou roda o mesmo comando como subprocesso (`web/command_jobs.py`, só `upscale-bench`, `catalog scan` e `catalog import-dat`).
- **Por quê.** Uma implementação por função (D14): o que o painel mostra é, por construção, o que o terminal faria. O subprocesso mantém o servidor leve e a saída ao vivo; o mesmo padrão já valia para as ferramentas.
- **Condições.** Parâmetro do navegador só vira argumento depois da validação (modelo, tile, caminho absoluto existente, dispositivo); um comando ou execução por vez; ações que mudam arquivos (restaurar, apagar) pedem confirmação e antes simulam; imagens vão pelo servidor (a CSP bloqueia `file://`), só de `paths.images`, com miniaturas em cache limitado.
- **Custo aceito.** Apagar originais pelo painel é um clique a mais perto do perigo: por isso mostra o espaço, pede confirmação, e "apagar tudo" (0 dias) exige um campo próprio na API.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_web_server.py::TestOriginals`; `tests/unit/test_web_commands.py`; `tests/e2e/test_panel_browser.py`; `tests/integration/test_triage_browser.py`.

## D25. DATs baixados e empacotados localmente; envio só por ordem do dono

- **Decisão (dono, EVS-WO-008).** O EmuPipeline busca DATs (FBNeo, libretro, MAME) como busca ferramentas, e empacota o que baixou para um backup. O envio ao Internet Archive não faz parte desta entrega.
- **Por quê.** DATs mudam e somem; guardar cada versão com a origem e a soma permite refazer um catálogo antigo. O pacote é uma pasta comum com `MANIFEST.json` e `SHA256SUMS`: qualquer um confere com `sha256sum -c`.
- **Condições.** Só GitHub por HTTPS; um arquivo só vira DAT depois de ser lido como DAT; a versão antiga nunca é apagada; o pacote não concede licença (cada arquivo mantém a dos autores) e o README diz isso; publicar é decisão do dono, com a conta dele, depois de conferir as licenças.
- **Custo aceito.** URLs e o padrão do arquivo do MAME não foram vistos de onde foi escrito: `emupipeline dats check` os confere.
- **Data.** 2026-12.
- **Testes.** `tests/unit/test_dats.py`, `test_dats_cli.py`, `test_dats_details.py`, `test_archive.py`, `test_archive_cli.py`.

## D26. `main` é o ponto estável; toda mudança entra por PR

- **Decisão (dono, 2026-12-10).** A branch `main` é a versão que funciona. O trabalho acontece numa branch de trabalho e entra na `main` por pull request; só o dono faz o merge. Ninguém envia direto para a `main`.
- **Por quê.** Antes havia uma branch só, com cada commit indo direto para o que o dono usa: sem ponto para voltar, sem revisão antes de entrar, sem comparação entre versões. Com a `main`, "a versão de ontem" existe, e o CI verde do PR vem antes do merge, não depois.
- **Condições.** O dono liga a proteção da `main` no GitHub (Settings → Branches: exigir PR e os checks do CI); a sessão de trabalho não tem acesso a essa tela. Tag `v*` publica um GitHub Release e tenta o PyPI: só por ordem do dono.
- **Custo aceito.** Um passo a mais (abrir o PR e fazer o merge) a cada entrega.
- **Data.** 2026-12.
- **Testes.** Os checks do CI no PR (`ci.yml`, `mutation.yml`).

## D27. Só PC: o programa e o painel não miram Steam Deck nem celular

- **Decisão (dono, 2026-12-10).** O EmuPipeline roda no PC (Linux desktop), e o painel é usado num navegador do PC. Steam Deck e celular não são alvos: não se testa, não se otimiza e não se escreve código para eles.
- **Por quê.** É onde o dono usa o programa. Esforço em telas de 390 px ou no modo de jogo do Deck é trabalho sem uso.
- **Na prática.** Checagens de layout no navegador usam tamanhos de janela de PC (ex.: 1920×1080 e uma janela estreita de PC). O que já existe para outros aparelhos (perfil `deck` do normalize, destino `user` no SteamOS) fica como está até o dono decidir.
- **Data.** 2026-12.

## D28. O binário leva o Python 3.13

- **Decisão (dono, 2026-12-18: "escolha a versão de python mais estável").** O binário da release (PyInstaller) e o futuro AppImage são feitos com o Python 3.13. O pacote continua aceitando 3.11–3.14, e o CI testa as quatro.
- **Por quê.** O 3.13 já tem mais de dois anos de correções e nenhuma mudança de comportamento pendente; o 3.14 ainda muda coisas que o programa usa (ex.: o filtro padrão do `tarfile.extractall`, que quebrou um teste). Quem usa o binário não escolhe o Python: ele deve ser o mais previsível.
- **Reabrir.** Quando o 3.14 tiver o mesmo tempo de correções (fim de 2027), ou se uma dependência deixar de suportar o 3.13.
- **Teste.** `tests/conventions/test_ci.py::test_the_binary_is_built_with_the_stable_python`.

## D29. Nada é pulado em silêncio; grande para o upscale é acima de 4K

- **Decisão (dono, 2026-12-30: "Imagem grande para mim é maior que 4k").** O upscale só recusa por tamanho a imagem com lado maior acima de 3840 px (`upscale.max_long_side`; 0 = sem limite); imagem quase de uma cor só também é ampliada (dono, 2026-12-31). Antes usava o limite da triagem (640 px), que pulava quase toda capa. E todo step diz no resumo quantos arquivos pulou, por quê e qual opção muda isso; se pulou todos, é um aviso. Formatos e pastas não lidos também aparecem.
- **Simulação igual à execução.** Simular e auditar medem as imagens (só leitura, sem gravar no cache) e contam o que a execução real faria.
- **Custo.** Medir era lento em imagem grande (contar as cores de 12 MP: 32 s). O tamanho vem do cabeçalho e as cores, de uma amostra; a imagem inteira só é contada se a amostra tem até 4096 cores.
- **Data.** 2026-12.
- **Testes.** `test_upscale.py::TestRoute`, `::TestSimulationMatchesTheRealRun`; `test_processor.py::TestSkipsAreExplained`; `test_imaging.py::TestColorsOfALargePicture`.

## D30. ROMs: a BIOS vai sempre, o clone fica quando falta o principal, e o que não vai é dito

- **Decisão (dono, 2026-12-31).** A BIOS nunca é filtrada. Um jogo por família, mas pelo que o usuário tem: o principal; sem ele, o melhor clone (oficial antes de hack e bootleg, depois a região). Todo arquivo que não vai sai no log e no relatório, com o motivo.
- **Por que não o `--single` do igir.** Ele escolhe o principal antes de ver o que há na pasta: quem só tinha o clone ficava sem os dois. O step roda `igir report` (só lê), escolhe em `core.romset` e passa ao igir um DAT com os escolhidos.
- **O que sai do DAT antes do igir.** ROMs da BIOS repetidas nos jogos e as `nodump` (ninguém as tem): por falta delas o igir recusava zips completos (6% numa amostra de 2.004 jogos do FBNeo). `--allow-excess-sets`: arquivo a mais no zip não o recusa. Pastas ocultas (originais guardados) não são lidas.
- **`roms.organize_subfolders`** não fazia nada. Agora funciona, desligada por padrão (o EmuDeck quer os zips na pasta do sistema); o schema 6 desliga quem a tinha ligada.
- **Data.** 2026-12.
- **Testes.** `test_igir_real.py` (igir real), `test_rom_manager.py`, `test_romset.py`.

## D31. Catálogo e painel: nada some nem é dado como diferente sem aviso

- **Decisão (dono, 2026-12-31).** Corrigir as 11 travas silenciosas achadas no catálogo e no painel.
- **Comparar.** "Outra versão" só quando os dois foram lidos e há uma leitura em comum; senão, "não deu para comparar". O hash completo de arquivo grande guarda também a impressão rápida, que é o que o outro dispositivo pode ter.
- **`Emulation` do EmuDeck.** `bios` não prova que a pasta é a de ROMs. A varredura antiga da pasta de cima sai do catálogo (só linhas do banco).
- **Links.** São seguidos, menos os que dão no que a varredura já lê. Link sem destino (SD desligado) impede a remoção, como uma pasta ilegível.
- **Listas padrão.** Continuam (mídia, saves), mas a varredura diz o que pulou, e `!nome` lê um nome da lista.
- **Data.** 2026-12.
- **Testes.** `test_scanner.py` (`TestLinks`, `TestWhatIsSkippedIsTold`, `TestErrorsAreRetried`, `TestEmulationFolder`), `test_diff.py`, `test_panel_browser.py::test_catalog_scan_from_the_panel`.

## D32. Steps e comandos: o texto do usuário vence, e todo limite é dito e configurável

- **Decisão (dono, 2026-12-31).** Corrigir as 14 travas silenciosas achadas no resto do sistema.
- **gamelist.xml.** O que já está no arquivo vence o do DAT. O step não sabe quem escreveu o texto (usuário, scraper ou ele mesmo), então só troca o vazio, a descrição `Driver: …` e a imagem que não existe mais. Custo: um gênero novo do catver.ini não substitui o antigo; apague o campo.
- **Comparar.** Igual é mesmo nome e mesmo conteúdo. Só lê os de tamanho igual; pastas grandes demoram mais.
- **Limites de tempo.** Continuam os mesmos (60 min por vídeo e por jogo, 30 por imagem no upscale, 120 no igir), mas são campos do config, em minutos, com 0 = sem limite, e a mensagem diz qual foi. O ImageMagick usa `imaging.limits.time` (em segundos); nele, sem limite é `0`: com `unlimited` ele aborta na hora.
- **`tools.<id>.path`** vale para o executável principal; um nome que não existe é erro (D13).
- **Pasta que não abre** passa pelo `on_skip` do `walk_files`, e o step a cita.
- **Data.** 2026-12.
- **Testes.** `test_metadata.py::TestTheUserTextWins`, `test_ports.py::TestEditedLaunchers`, `test_compare.py::TestContent`, `test_compress.py::TestWhatIsNotCompressedIsTold`, `::TestTwoDiscsOneName`, `test_optimize.py::TestWhatTheMp4CannotHold`, `::TestTimeLimit`, `test_locate.py::TestConfiguredName`, `test_imaging.py::TestTimeLimit`.

## D33. Nenhum arquivo se perde: provado por simulação, e a imagem continua a mesma imagem

- **Decisão (dono, 2026-12-31).** Simular todos os fluxos, garantir que nada se perde, sem trava silenciosa.
- **A prova.** Uma coleção com arquivos do usuário em toda pasta que algum step toca; o programa roda como no terminal, com as ferramentas reais. Depois de cada step, o SHA-256 de cada arquivo tem de estar em algum lugar do disco; no fim, restaurar devolve tudo. O mesmo com o processo morto antes da N-ésima operação de arquivo (audit hook do Python). Ler o código não tinha achado as duas perdas (steps 1 e 4).
- **Pasta recriada (step 4).** A marca lista o que o programa gravou, com tamanho e data. O resto é do usuário: recusa. Marca antiga, sem a lista: só passam os nomes que serão gravados de novo.
- **Animação.** Fica de fora de todo step de imagem: os steps gravam uma imagem só.
- **Metadados.** `strip` tira tudo menos o perfil de cor; a rotação é aplicada antes. Os argumentos do preset não mudaram, então nada já feito é refeito.
- **Upscale.** A saída tem de ter o tamanho exato e parecer a original: diferença de até 60% da variação da original (uma imagem de uma cor só erra pelo menos 100%), com piso de 0,05.
- **Vídeo.** O step existe para diminuir. O que não diminui fica, e a tentativa é lembrada.
- **RVZ.** `dolphin-tool verify` sai com 0 para um arquivo corrompido; vale o SHA-1 do disco (`-a sha1`), igual ao da origem. Versão fixada: 0.2512.1 (0.2603.4 a 0.2606.2 caem com SIGSEGV ao converter). O CI roda `dolphin-tool` e `maxcso` de verdade: com o programa simulado, ninguém viu que a compressão para RVZ não funcionava.
- **Data.** 2026-12.
- **Testes.** `test_no_file_loss.py`, `test_image_safety_real.py`, `test_transaction.py::TestReplaceDirectoryKeepsTheUsersFiles`, `test_compress.py::TestSheetWithMissingTracks`, `test_space.py::TestDiskFull`, `test_imaging.py::TestSamePicture`.

## D34. Sai o que apaga sem volta e o que não é da função do programa

- **Decisão (dono, 2026-12-31).** De sete sugestões, cinco saíram. Ficaram o step 3 (validar romset) e o step 11 (Ports).
- **`safety.delete_mode: permanent`.** Era a única opção que apagava arquivo do usuário sem volta (muda a D1). O espaço só volta com `emupipeline trash purge`. Execuções antigas com arquivos apagados de vez ainda aparecem em `trash list`.
- **Cópia do step 4.** Apagava e recriava uma pasta; foi uma das perdas da D33. O step só lê. `replace_directory` e a marca `.emupipeline-folder` saíram junto.
- **Step 10 (KPI).** Cada step já mostra o que economizou. O número 10 não é reaproveitado.
- **Tamanho `deck` do step 16.** Só PC (D27). Os presets perderam o sufixo (`normalizar_capa_tv` → `normalizar_capa`).
- **PyPI.** O dono prefere o binário; a tag cria só o GitHub Release.
- **Config.** O esquema 7 tira os campos de quem já os tinha (a nota fica no log de depuração); um preset seu `<nome>_tv` continua em uso.
- **Data.** 2026-12.
- **Testes.** `test_config.py::TestRemovedInSchema7`, `test_compare.py::TestOnlyReads`.

## D35. A pessoa preenche só o que usa

- **Decisão.** Nenhum caminho é obrigatório: `paths.*` tem padrão dentro de `global.base_dir`. Cada step declara as entradas de que precisa (`StepMeta.needs`); o painel mostra o que falta e não marca o step.
- **Motivo.** Eram 8 campos obrigatórios em duas abas para converter capas, e 7 steps vinham marcados mesmo sem ter como rodar.
- **Sem trava silenciosa.** O step que fica de fora diz por quê, e continua podendo ser marcado à mão (ele para com o próprio erro).
- **Fila curta no executor.** `run_parallel` mantém até 4 arquivos por worker na fila. Enviar todos fazia o laço revisitar a lista inteira a cada arquivo.
- **Arquivos ao mesmo tempo.** Um por núcleo, até 8: cada ImageMagick pode usar 1 GB.
- **Data.** 2026-12.
- **Testes.** `test_config.py::TestDescriptions`, `::TestRefusalInPortuguese`, `test_processor.py::TestLargeBatch`, `test_web_server.py::TestInfo`, `test_panel_browser.py::test_first_run_from_settings_to_undo`.

## D40. Uma identidade para box3d, ESTh e EmuPipeline

- **Decisão (dono, 2027-01-01).** Os três projetos usam as mesmas cores, fontes e forma de marca (EVS-WO-009). A tabela de cores é a que este painel já tinha.
- **Papel das cores.** Ciano: ação, seleção, foco, link e andamento. Vermelho: muda ou apaga arquivos, erro. Amarelo: falta algo. Verde: terminou bem. Magenta: só a marca.
- **Ícones.** Traço em `ui/icons/*.svg`, na cor do texto; nada de emoji, que muda de um sistema para outro. Todo estado tem ícone e texto, nunca só a cor.
- **Fontes.** Barlow Condensed na marca, Inter na interface, Share Tech Mono em caminhos, valores e log. Servidas pelo programa, com a licença OFL ao lado.
- **Testes.** `test_web_server.py::test_brand_color_only_in_the_brand_and_accent_not_in_titles`, `::test_every_font_of_the_style_is_in_the_package_with_its_license`, `::test_the_icon_is_in_the_tab_and_in_the_header`, `::test_icons_are_drawn_not_emoji`, `test_panel_browser.py::test_panel_opens_on_settings_when_nothing_is_configured`.

## D39. Um step tem nome, não número

- **Decisão (dono, 2027-01-01).** O número do step sai da tela, do terminal, das mensagens e dos guias.
- **Motivo.** O número não dizia a ordem (o 12 rodava antes do 5), tinha buracos (10 e 14) e, com a sequência configurável, a tela mostrava dois números diferentes para o mesmo step.
- **Por que não renumerar.** Um comando antigo passaria a rodar outro step, calado. Com nome, `--step 7` é recusado e a mensagem diz `upscale_images` (`core/registry._OLD_NUMBERS`).
- **Registros antigos.** Este arquivo, `EVIDENCE.md`, o CHANGELOG e as ordens de serviço mantêm os números da época; a correspondência está no topo do `EVIDENCE.md`.
- **Testes.** `test_cli.py::TestArgumentValidation::test_an_old_number_is_refused_with_the_name`, `test_registry.py::TestFindStep`, `test_rules.py::test_no_step_is_called_by_a_number`.

## D38. O painel mostra uma área por vez

- **Decisão (dono, 2027-01-01).** Rever estética e facilidade de uso com base em padrões internacionais, mantendo o visual escuro com ciano e magenta.
- **Referência.** WCAG 2.2 AA (contraste, foco, teclado, alvo de clique, zoom de 400%) e ISO 9241-110 (uma tarefa por tela, nomes claros, estado sempre visível). É um alvo testado por programa, não uma certificação.
- **Áreas.** Cada uma tem endereço próprio (`#imagens`), então "voltar" e favoritos do navegador funcionam. Configurações continua uma janela, aberta de qualquer área.
- **Cores.** Só por variáveis em `:root`; o tema claro troca as variáveis. Cor fixa numa regra quebra um dos temas.
- **Testes.** `test_panel_browser.py::test_areas_theme_and_readable_text`, `::test_every_screen_meets_wcag_22_aa` (os dois temas), `::test_everything_works_from_the_keyboard_and_zoomed`.

## D37. A pessoa escolhe a ordem; o programa avisa

- **Decisão (dono, 2027-01-01).** Steps e sequência configuráveis, com favoritos.
- **Ordem.** Cada step declara o lugar recomendado (`StepMeta.place`) e de quais outros depende (`StepMeta.after`, com o motivo). Uma ordem ao contrário gera aviso, na tela e no log; nunca recusa. O pipeline automático continua igual.
- **Favoritos.** Tabela própria em `settings.db`: salvar um não cria versão da configuração, e voltar a uma versão antiga não apaga favoritos. `config export` não os leva. Opções de cada step (qualidade, tamanhos) continuam na configuração, para todos.
- **Modo salvo.** Um favorito em modo Executar ainda pede a confirmação do painel. No terminal, `--dry-run` e `--audit` valem mais que o modo salvo.
- **Testes.** `test_favorites.py`, `test_pipeline.py::TestSequence`, `test_web_server.py::TestFavorites`, `test_panel_browser.py::test_sequence_and_favorites`.

## D36. O resultado tem que aparecer no ES-DE, no jogo certo

- **Decisão.** O padrão segue o que o ES-DE lê, conferido no código dele: imagem em `<mídia>/<sistema>/<tipo>/<nome da ROM>`, `<path>` relativo à pasta de ROMs do sistema. Configuração anterior ao schema 8 continua em `subfolders`.
- **Motivo.** Os steps terminavam verdes, e o ES-DE não mostrava nem os jogos nem as capas.
- **Título (`core/titles.py`).** Uma capa no jogo errado é pior que nenhuma. No aproximado, um erro de digitação passa; número ou palavra diferente, não. O título vale também sem o subtítulo, se só um jogo o tiver, e pelo outro nome (depois de ` / `).
- **`gamelist.xml` ilegível não é tocado.** Ele pode ter favoritos e contagem de partidas que não existem em outro lugar.
- **Pipeline no terminal.** Entrada nunca configurada: o step fica fora, com aviso. Configurada e ausente: erro (`core/needs.py`, a mesma regra da etiqueta do painel).
- **Acessibilidade é teste.** `tests/e2e/browser/keyboard_check.js` percorre o painel só com o teclado, e com zoom.
- **O lugar da ROM manda.** Se a ROM já está na biblioteca, a capa segue a subpasta e o nome do arquivo dela, não o `roms.organize_subfolders`.
- **Conferido no ES-DE 3.5.0** (compilado do código oficial, tela virtual, 2026-12-31): jogos, nomes, capas, clone, ROM em subpasta, Ports com um item só, pastas de originais invisíveis. Um favorito marcado no ES-DE continua depois do step 9. As ROMs e as capas eram de teste, e nenhum jogo foi aberto.
- **Não verificado.** Um leitor de tela real.
- **Data.** 2026-12.
- **Testes.** `test_titles.py`, `test_organize.py::TestEsDeLayout`, `test_metadata.py`, `test_config.py::TestSchema8`, `test_cli.py::TestModesAndOptions`, `test_panel_browser.py::test_everything_works_from_the_keyboard_and_zoomed`.

## Outras escolhas de especialista (EVS-WO-003, seção 2)

| Função | Especialista | Saiu | Teste |
|---|---|---|---|
| Validar o config | pydantic (dependência obrigatória) | validação básica de reserva | `test_single_source.py::test_no_optional_fallbacks` |
| Abrir pasta | `xdg-open` | `open` | `test_single_source.py::test_open_folder_uses_only_xdg_open` |
| Rodar programa externo | `core/exec.py` | 7 chamadas soltas | `test_single_source.py::test_external_programs_only_through_core_exec` |
| Hash de arquivo | `core/hashing.py` | 5 cópias | `::test_file_hashes_only_in_core_hashing` |
| Tamanho legível | `core/progress.human_size` | 2 cópias | `::test_human_size_only_in_core_progress` |
| Caminho de programa no config | `tools.<id>.path` (schema 2) | 5 chaves espalhadas | `tests/unit/test_config.py` (migração) |
| Índice de ZIP | `zipfile` (stdlib, no processo) | — | mais rápido que um 7-Zip por arquivo |
| Índice de 7z | 7-Zip (`7zz`) | — | especialista do formato |
| Extrair download no instalador | `zipfile`/`tarfile` | — | o instalador não pode depender do que ele instala |
| Título aproximado | `difflib` | — | D17 |
| Percorrer pasta do usuário | `core.paths.walk_files` | 11 `rglob` soltos | `test_single_source.py::test_recursive_walk_only_in_core_paths` |

---

## Valores fixados

| Valor | Onde | Por quê | Reabrir se |
|---|---|---|---|
| `images.fuzzy_threshold: 0.80` | config, `step_organize` | Abaixo disso os falsos positivos crescem rápido nos DATs de arcade (nomes curtos e parecidos). Acima, perde variações de pontuação e região. | Houver um conjunto de teste rotulado que mostre outro ponto melhor. |
| ~~`MIN_WEBP_BYTES = 50`~~ (removido na WO-005) | ~~`core/utils.py`~~ | Só um filtro barato contra arquivo vazio. A garantia de verdade é a decodificação (D2). | Nunca isoladamente: o tamanho não prova nada sobre o conteúdo. |
| `compress.verify_level: basic` | config, `step_compress` | `chdman verify` já lê tudo; o RVZ é comparado com a origem (D33). Para CSO/ZSO, `full` descomprime o jogo inteiro (lento, pede espaço). | `maxcso` ganhar um `verify` próprio. |
| `compress.dvd_codec: zstd` | config, `step_compress` | Medido em 532 MB: 40 s contra 150 s para comprimir, 2,5 s contra 10,9 s para extrair num núcleo, 281 MB contra 276 MB. É o que o EmuDeck usa; PCSX2 2.0 e PPSSPP 1.17 trazem o zstd. CD continua no padrão do `chdman`. | Emulador em uso que não leia zstd: `chdman`. |
| Disjuntor: 10 erros seguidos, ou 20% dos tentados com pelo menos 3 erros | `safety.breaker`, `core/progress.BreakerLimits` | Um codec ausente ou binário errado faz todo arquivo falhar; parar cedo evita horas de erros iguais. Pulados não contam. Ajuste por step em `safety.breaker.steps`. | Um step legítimo tiver taxa de erro alta por natureza. |
