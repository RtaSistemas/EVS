# Changelog

Todas as mudanças notáveis deste projeto são documentadas aqui.

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/).
Versionamento segue [Semantic Versioning](https://semver.org/lang/pt-BR/).

---

## [Não lançado]

---

## [5.1.1] — 2027-01-01

Resumo para quem usa: `docs/releases/v5.1.1.md`.

### 🎨 Identidade comum com o box3d e o ESTh (EVS-WO-009, D40)

- **Ícone** na aba do navegador e no topo; o nome em Barlow Condensed.
- **Inter** no lugar da Exo 2 na interface. Share Tech Mono continua em caminhos, valores e log.
- **Cores com papel:** magenta só na marca (a barra de andamento ficou ciano); títulos na cor do texto. Os valores não mudaram.
- **README** com a capa nova e os outros dois projetos.

- **Ícones desenhados** no lugar dos emojis, e em todo estado (Conectado, Concluído, falta…), na cor do texto.

### 🐛 Corrigido

- **Primeira abertura:** sem configuração, Catálogo, DATs, Triagem e Originais ficavam em "Carregando…" para sempre. Agora dizem que falta configurar, e o aviso do topo é amarelo: não é erro.
- **Release sem binário:** um teste do painel lia o log antes de ele ser desenhado, falhou na tag `v5.1.0` e impediu a publicação dos arquivos.

---

## [5.1.0] — 2027-01-01

Resumo para quem usa: `docs/releases/v5.1.0.md`.

### ⚠️ Os steps têm nome, não número (2027-01-01)

- **Terminal:** `--step compress_roms` no lugar de `--step 12`; o mesmo em `--skip` e em `favorites save --steps`. Um número antigo é recusado, com o nome certo na mensagem, e nada roda.
- **Painel:** o único número que sobrou é a posição na sequência. A lista segue a ordem recomendada dentro de cada grupo.
- **Menu do terminal:** linhas de 1 a 14, sem buracos.
- **Favoritos salvos** continuam valendo (guardam o nome).
- **Plugins:** `StepMeta` não tem mais `menu_number`.

### ★ Documentação refeita (2027-01-01)

- **O README agora cabe em uma página:** o que é, como instalar e o primeiro uso. O resto virou 14 guias em `docs/`, em inglês no estilo ASD-STE100 (frases curtas, uma instrução por frase). O dicionário oficial não foi conferido palavra por palavra.
- **Imagens novas** de cada área do painel, e diagramas revistos.
- **Um teste confere os guias:** tamanho das frases, links, imagens, nomes de configuração e a tabela de steps.
- **Corrigido:** a primeira simulação do pipeline terminava com erro no step 9, porque a pasta de ROMs ainda não existia. Agora avisa e conclui.
- **Corrigido:** o painel contava um programa opcional (7-Zip) como ferramenta que falta para um step.

### ★ Painel redesenhado (2027-01-01)

- **Uma área por vez:** Executar, Imagens, Catálogo e DATs, Resultados, Ferramentas e pastas. Antes, 13 cartões dividiam a mesma tela.
- **Letra de 13 px para cima** (antes, até 8 px), sem textos em maiúsculas, com um botão principal por área.
- **Tema claro**, lembrado neste navegador. O escuro continua o padrão.
- **O andamento aparece no menu** em qualquer área.
- **Corrigido:** depois de uma conversão, a prévia ainda oferecia as imagens antigas e respondia "Imagem não encontrada".
- **Corrigido:** uma mensagem de erro cobria os botões do cabeçalho.

### ★ Sequência dos steps e favoritos (2027-01-01)

- **Você escolhe a ordem dos steps** no painel: arraste, ou use os botões ↑ e ↓. Uma ordem que estraga o resultado gera aviso e não bloqueia.
- **Favoritos com nome** guardam os steps, a ordem, o modo, os arquivos ao mesmo tempo e o que fazer se um step falhar. No terminal: `emupipeline --favorite "Só imagens"` e `emupipeline favorites list|save|delete`.
- **A ordem recomendada inclui os steps manuais.** Antes, "Ampliar" marcado junto com o pipeline rodava por último, depois do WebP e do `gamelist.xml`.

### 🔬 Revisão com prova real: step 12, comprimir ROMs (2027-01-01)

- **Um `.bin` sem `.cue` travava o step por uma hora** (o `chdman` gira para sempre com ele). Agora é comprimido, com um `.cue` temporário; BIOS e faixa solta são puladas, com o motivo.
- **Três arquivos ruins paravam o lote inteiro.** Vazio, cortado, sem faixa ou que não é disco de GameCube/Wii: pulados antes de chamar o programa, e a simulação já diz quais.
- **CUE feito no Windows funciona:** com BOM, com maiúsculas diferentes ou com acento noutra codificação. O seu `.cue` não muda.
- **Do EmuDeck:** ISO de PS2 com zstd (`compress.dvd_codec`), umas 4 vezes mais rápida para comprimir e para ler, cerca de 2% maior; PSP também em CHD (`psp_format: chd`); `.cue` de Dreamcast; pastas `cdtv` e `cdimono1`.
- O CHD de um DVD é comparado com a ISO de origem (SHA-1), e não só conferido por dentro.
- O resumo diz que `delete_original`, ligado depois, não tira os originais já comprimidos.

### 🔬 Revisão com prova real: step 11, atalhos de Ports (2027-01-01)

- **Um nome de pasta podia executar um comando.** O ES-DE entrega a linha `Exec=` ao shell sem desfazer o escape: uma pasta com `` `comando` `` no nome rodava o comando, e com `$` ou aspas o jogo não abria. Esses caracteres viram `_` no arquivo do atalho.
- **O programa sem permissão de execução abre.** Saído de um zip, ele dava "Permission denied", ou nem era achado.
- **O programa certo é escolhido:** pelo conteúdo (num disco NTFS, `LICENSE` era escolhido), com os auxiliares por último (o relator de falhas do Unity ganhava do jogo) e também em subpastas (`Jogo/Jogo-1.0/…`).
- Depois do primeiro jogo Windows, o ES-DE listava os programas do Wine como jogos (16 viravam 220).
- Um nome de pasta fora do UTF-8 parava o step, e os ports seguintes ficavam sem atalho.
- `output_dir` igual a `source_dir` é recusado: o atalho ia para dentro do jogo e, em jogos abertos por script, abria a si mesmo.
- Avisos novos: wine, gamemoderun ou mangohud que faltam; arquivos soltos; atalhos sem o jogo; variável com nome inválido.
- GameMode e MangoHud valem também nos jogos Windows. A simulação não anuncia o que já está pronto.
- Os atalhos existentes são gerados de novo uma vez; os anteriores ficam nos originais.

### 🔬 Revisão com prova real: step 9, gamelist.xml (2027-01-01)

- **Ano e fabricante no ES-DE.** O DAT já trazia os dois e o step jogava fora; a tela do jogo ficava vazia. Quem publicou sob licença vai em "publisher". O que você ou o scraper gravou continua vencendo.
- A simulação e a auditoria leem o `gamelist.xml` que já existe: dizem quantos jogos são novos, se nada mudaria, e dão erro se ele não dá para ler. Antes prometiam o que a execução recusava.
- BIOS (`neogeo.zip`) não entra mais como jogo.
- Uma pasta com nome fora do UTF-8 derrubava o step e nenhum gamelist era feito. Agora só esse jogo fica de fora, com o motivo.
- O clone sem gênero no `catver.ini` usa o do original. Gênero vazio não é mais gravado.
- O cache do DAT é refeito uma vez, sozinho.
- Painel: depois de qualquer execução, os pontos das pastas e os avisos "falta: …" se atualizam sem recarregar a página. "entries" agora é "jogos na lista".

### 🔬 Revisão com prova real: step 8, vídeos (2027-01-01)

- **Vídeos estragados não param mais o lote.** Três arquivos vazios ou cortados paravam tudo, e rodar de novo parava no mesmo lugar: os bons nunca eram feitos. Agora são pulados com o motivo, também na simulação. Um vídeo cortado é lembrado.
- Passam a funcionar: vídeo com capa embutida (a capa continua capa), com largura ou altura ímpar, e com áudio ADPCM ou WMA (vira AAC; PCM também).
- Com `smart_skip: false`, cada execução recomprimia o próprio resultado e perdia qualidade sem fim. Agora não repete.
- AV1 não é mais reencodado para H.265, que é menos eficiente.
- Uma leitura do `ffprobe` por vídeo antes de decidir; antes, duas.

### 🔬 Revisão com prova real: step 16, normalizar (2027-01-01)

- **Imagem que já está certa não é regravada.** Um JPEG ou WebP que já cabia era comprimido de novo, perdia qualidade e ainda ocupava a pasta de originais. Agora conta como "já estavam no tamanho".
- Logo em WebP continua WebP. Antes virava um PNG até seis vezes maior. JPEG, BMP e GIF viram PNG (o GIF também no step 13: ele não guarda borda suave).
- Restos ocultos (`.emupipeline-partial-*`) de um programa encerrado à força são removidos depois de 1 hora também pelos steps de imagem (6, 7, 13 e 16). Antes ficavam para sempre.
- A dica de imagens sem perfil diz quais nomes de pasta o step procura.

### 🔬 Revisão com prova real: step 13, presets de imagem (2027-01-01)

- **Logo branco não some mais.** `logo_transparente` (e `normalizar_logo`, do step 16) apagava todo o branco da imagem. Agora só o fundo, a partir da borda; uma imagem que já é transparente não perde nenhuma cor. Um logo estragado pela versão anterior volta com `emupipeline trash restore`. Para tirar também o branco de dentro: `{transparent: {inside: true}}`.
- Imagem de uma cor só virava 1 pixel vazio no corte da margem. Agora fica como estava, com o motivo.
- Logo em JPEG ou BMP com fundo transparente vira PNG. Antes o fundo voltava branco, sem aviso.
- WebP sem perda continua sem perda, e pixel art em WebP é ampliada sem criar cores.
- `jpeg_ruim` e `scan_antigo`: a mediana apagava detalhe e piorava um JPEG comum; agora é o `despeckle`. `capa_desbotada` e `scan_antigo` esticam menos o contraste.
- Novo: `imaging.apply.folders`, para aplicar o preset só em algumas pastas (ex.: `marquees`).
- Arquivo vazio, cortado ou que não é imagem: pulado com o motivo, também no step 16. A simulação conta igual à execução.

### 🔬 Revisão com prova real: step 7, ampliar imagens (2027-01-01)

- Nitidez depois de ampliar: fora do padrão. Medida com arte real, ela criava halos e afastava a imagem da verdadeira. Quem quiser escolhe `upscale.post_preset: nitidez_upscale`; uma configuração que já grava esse valor continua com ele.
- Pasta de modelos própria (`upscale.models_dir`) com qualquer nome: sem "models" no caminho, todas as imagens falhavam.
- Resultado grande demais para o formato (WebP: 16383 pixels): a imagem é pulada antes do trabalho, com o motivo. Antes falhava depois de ampliar.
- Arquivo vazio, cortado ou que não é imagem: pulado com o motivo, sem erro no step e sem parar o lote.
- Imagem com 1 pixel de lado não vai para a rede (dava erro sem haver defeito).
- Mais rápido: com uma imagem por vez, o ImageMagick usa todos os núcleos. Em 7680x3840, o trabalho fora da rede caiu de 31 s para 11 s.
- Ctrl+C, em todos os steps que trabalham em lote: o que está na fila não começa mais. No step 7, a imagem interrompida não conta como erro.

### 🔬 Revisão com prova real: step 15, triagem de imagens (2027-01-01)

- Borradas: a medida antiga deixava passar a maioria das capas borradas; a nova não depende do contraste.
- Pixel art: foto em tons de cinza e PNG de 256 cores não entram mais. No step 7 elas seriam ampliadas com pixels estourados.
- Duplicadas: os pixels são comparados. Antes, 64 artes diferentes formavam um grupo só.
- Estragadas: arquivo vazio, cortado ou que não é imagem aparece no relatório, com o motivo.
- Relatório e painel: pasta e tamanho de cada imagem; pixel art também no HTML; nome que não é UTF-8 não derruba o relatório.
- Mais rápido: 223 artes em 37 s (eram 144 s); na segunda vez, 1,5 s (eram 26 s).
- Configuração: `imaging.triage.blur_detail` no lugar de `blur_sharpness` e `pixel_art_min_sharpness` (a migração avisa se você tinha mudado).

### 🔬 Revisão com prova real: step 6, converter para WebP (2027-01-01)

- Cor mais fiel (*sharp YUV*) com a mesma qualidade 85 e o mesmo tempo; vale também para upscale, presets e normalizar.
- Arte de cor chapada fica sem perda quando isso dá o arquivo menor. Antes, algumas ficavam maiores e piores que o PNG.
- `sf2.jpg` e `sf2.png` juntos: na segunda execução, o que tinha sido pulado trocava o WebP do outro. Agora continua pulado, com aviso.
- Um WebP que é outra imagem com o mesmo nome: ficam os dois. Antes, o PNG ia para os originais como "já foi feito desta imagem".
- Arquivo vazio, cortado ou página da internet, e imagem maior que o WebP aceita: pulados com o motivo, e a simulação também diz quais são os estragados.
- Painel: um nome de arquivo que não é UTF-8 dava "Erro interno do painel" na Prévia.

### 🔬 Revisão com prova real: step 5, organizar imagens (2027-01-01)

- Imagens do LaunchBox (`Metal Slug 2-01.png`) e do Skraper (`sf2-image.png`) agora casam. Antes, quase nenhuma casava.
- O nome do libretro, com a versão inteira, acha a versão exata. Antes, a capa de um bootleg podia valer como a principal.
- Um jogo fica com uma imagem só: `sf2.png` e `sf2.webp` não ficam mais juntos.
- `Darius_II.png` não vai mais para o *Darius*; *F-Zero* não é mais "Zero".
- Entre duas capas iguais, vence a região que vem antes em `roms.filter_regions`, e não a ordem alfabética.
- Arquivo vazio, cortado ou página da internet salva como `.png` não vira capa; o log diz quais, e diz os links quebrados e os nomes parecidos para conferir.
- Se nenhum step escolhido rodou (sem o DAT), a execução termina com erro. Antes, o painel mostrava "Concluído".

### 🔬 Revisão com prova real: step 4, comparar duas pastas (2027-01-01)

- O mesmo arquivo com outro nome aparecia como "só na pasta A" e "só na pasta B". Agora é
  "mesmo conteúdo, outro nome", com o nome do outro lado.
- A mesma pasta dos dois lados, uma dentro da outra ou um arquivo no lugar da pasta: o step
  para e diz qual é o problema (antes terminava com ✓ e uma conta sem sentido).
- Diz as pastas ocultas e os links quebrados que não leu, quando as duas estão vazias e
  quando são iguais. O "diferente" sempre diz onde está o outro.

### 🔬 Revisão com prova real: step 3, conferir ROMs (2027-01-01)

- O step agora confere o **conteúdo** de cada zip. Antes comparava só os nomes: um zip estragado, incompleto ou de outra versão contava como "Encontrado", e uma ROM boa com outro nome, como faltante.
- Diz o que falta em cada zip incompleto, o CHD e a BIOS que faltam, as repetidas e os pedaços.
- A lista de faltantes traz o título e o jogo principal, e não conta o que `roms.blacklist` tira.
- Step 2: uma ROM com acento em formato antigo (latin-1) sumia sem aviso; agora aparece com o motivo.

### 🔬 Revisão com prova real: step 2, organizar ROMs (2027-01-01)

- Um zip estragado não é mais copiado como bom. O igir confia no CRC escrito no zip; agora o conteúdo é lido, uma vez por arquivo.
- Uma ROM errada na saída (versão antiga ou meio copiada) é trocada pela certa, e a anterior fica nos originais. Antes, ela ficava lá e contava como boa.
- O motivo de cada arquivo que fica de fora é o verdadeiro: estragado, repetido, sem o disco (CHD).
- Sobras de uma cópia interrompida (`sf2.zip.1eu7o97`) são tiradas da saída.
- O log avisa de ROM de arcade solta, sem zip, e de quanto falta para conferir uma coleção grande.

### 🔬 Revisão com prova real: step 1, dividir o DAT (2026-12-31)

- Um arquivo que não é DAT (página da internet, zip, formato antigo) ou sem jogos agora é erro, e os DATs anteriores ficam. Antes, uma página salva como `.dat` terminava com ✓ e tirava todos os DATs da pasta.
- `roms.blacklist` vale pelo começo da palavra: `hack` tirava *Shackled* e *Chack'n Pop*. Os jogos que saem aparecem no log e em `blacklisted_games.txt`.
- Simular e auditar mostram exatamente os DATs que a execução grava.
- Memória com um DAT do tamanho do MAME: de 2 GB para 55 MB.
- Uma execução interrompida à força não deixa mais pastas ocultas `.txn_…`.
- `emupipeline config set` funciona numa máquina nova.
- O comando "Para desfazer" mostrado no fim da execução desfaz mesmo. Antes, ele recusava todo arquivo que manteve o nome (vale para todos os steps que gravam no lugar).

### 🎯 Faz o que promete: ES-DE, capa certa, teclado (2026-12-31)

**ES-DE e EmuDeck**
- As imagens vão para onde o ES-DE procura: `paths.images/<sistema>/<tipo>/<nome da ROM>` (`images.organization_mode: es-de`, o novo padrão, com `images.media_folder`). Uma configuração antiga continua em `subfolders`.
- Um clone que está na sua pasta de ROMs também ganha imagem.
- ROM em subpasta feita à mão (`capcom/dino.zip`): a capa vai para a mesma subpasta, onde o ES-DE procura.
- O `gamelist.xml` usa o caminho relativo à pasta de ROMs. Antes era relativo à pasta do próprio arquivo, e o ES-DE não achava os jogos.
- O emulador escolhido no ES-DE (`<alternativeEmulator>`) não atrapalha mais a leitura e continua no arquivo.
- Um `gamelist.xml` que não dá para ler não é tocado: o step para com erro. Antes ele era substituído.
- Atalhos de Ports: o ES-DE mostra só o `.desktop`, não o `autorun.sh` junto.

**Capa no jogo certo** (medido no DAT do FBNeo, 9.355 jogos)
- Número diferente é outro jogo. A capa de KOF 98 ia para o KOF 97, e a de Mortal Kombat 2 para o 3.
- O título vale sem o subtítulo e pelo outro nome: Metal Slug, Street Fighter II, Samurai Shodown e Darkstalkers agora casam.
- O jogo original vence o hack, o bootleg e o homebrew com o mesmo título.

**Terminal**
- `--pipeline` deixa de fora, com aviso, o step cuja entrada nunca foi configurada. Quem não tinha vídeos ficava sem o `gamelist.xml`. Uma pasta configurada que sumiu continua sendo erro.
- `emupipeline --help` lista os outros comandos.

**Acessibilidade do painel**
- Tudo funciona só com o teclado e com zoom de 200%: o foco está sempre visível e nunca atrás da barra.
- O leitor de tela ouve o andamento e os erros; todo botão tem nome; a página tem títulos.
- A mensagem de erro fica até ser fechada.

**Removido**
- `ports.rename_plus_folders`: não fazia nada (schema 8).

### 🚀 Desempenho e uso do painel (2026-12-31)

**Desempenho**
- **Lotes grandes:** o controle dos arquivos em paralelo ficava mais lento a cada arquivo da lista. Simular 5.000 imagens caiu de 13,4 s para 1,9 s.
- **Arquivos ao mesmo tempo:** o padrão é um por núcleo da CPU, até 8 (era sempre 4).

**Primeira configuração**
- A tela abre em **Comece aqui**, com 5 campos. Nenhum caminho é obrigatório: o que ficar vazio usa uma pasta dentro da pasta base.
- Cada campo tem um nome em português; a chave usada no terminal fica ao lado.

**Steps**
- Só vem marcado o que dá para rodar. O step diz o que falta (`falta: DAT mestre`), e o botão **Prontos** (antes "Pipeline") diz o que ficou de fora e por quê.
- A lista de steps vem primeiro, e Simular/Auditar/Executar fica sempre à vista, junto do botão.
- "apaga arquivos" virou "muda arquivos": os anteriores ficam guardados. A pasta de saída que o programa ainda vai criar não aparece mais em vermelho.
- **Desfazer** no resultado da execução, sem terminal.

### ✂️ Removido (2026-12-31)

- **`safety.delete_mode: permanent`:** nada mais é apagado sem volta. O espaço só é liberado com `emupipeline trash purge`.
- **Cópia do step 4** (`compare.copy_common`, `compare.output_dir`): o step só compara. A pasta que ele tinha criado fica como está.
- **Step 10 (relatório KPI).**
- **Tamanho `deck` do step 16** (`imaging.normalize.device`): normalizar usa sempre o de 1920×1080. Imagens já normalizadas passam pelo step mais uma vez.
- **Publicação no PyPI.**

A configuração antiga é convertida sozinha (esquema 7).

### 🛡️ Simulação de todos os fluxos: perdas e imagens (2026-12-31)

**Perda de arquivo, corrigida**
- **Dividir o DAT (step 1)** gravava por cima de um DAT seu com o mesmo nome. Agora o seu vai para os originais.
- **Comparar pastas (step 4), com cópia:** um arquivo seu posto na pasta de saída era apagado na execução seguinte. Agora o step para, diz qual é e não apaga nada.

**Acessibilidade do painel (WCAG 2.2 AA)**
- Texto cinza com contraste suficiente, botões e caixas de marcar com 24 px livres, estado das pastas lido por leitor de tela. O CI confere cada tela e janela com o axe-core.
- `archive pack` avisa quando um registro de downloads está ilegível.

**GameCube e Wii (RVZ), achado com o programa real**
- A compressão para RVZ nunca funcionou: faltava o tamanho do bloco, que o `dolphin-tool` exige. Os originais ficavam no lugar.
- A versão fixada do `dolphin-tool` (0.2606.2) caía durante a conversão. Agora é a 0.2512.1, a última que passou no teste de esforço.
- A conferência aceitava um RVZ corrompido. Agora o SHA-1 do disco no RVZ tem de ser o da origem.

**Imagens**
- Animação (GIF, WebP animado, APNG) virava o primeiro quadro, sem aviso. Agora fica como está e é contada.
- Foto com marca de rotação ficava deitada depois do normalizar e do upscale.
- O perfil de cor era apagado e as cores podiam mudar; CMYK passa a sair em sRGB.
- Os presets e o upscale gravavam WebP com a qualidade 75 do ImageMagick; agora vale `webp.quality`. O upscale trabalha sem perda até o arquivo final, e a pixel art ampliada é gravada sem perda.
- O upscale compara a saída com a original: imagem preta ou com lixo (GPU com defeito) não toma o lugar.
- Uma queda logo depois de gravar não faz mais o preset ser aplicado duas vezes.

**Travas e mensagens**
- Um `.cue`/`.gdi` com uma faixa que não está na pasta fazia o `chdman` rodar sem fim. Agora é um erro que diz a faixa.
- Vídeo que não ficaria menor não troca mais o original.
- Painel, escolher pasta: a lista que chegava devagar apagava o caminho que você estava digitando, e o Enter ia para outra pasta.
- Disco cheio é dito com essas palavras. Os motivos de recusa não aparecem mais como `Failed(reason=…)`.

**Prova:** `tests/integration/test_no_file_loss.py` roda todos os steps com os programas reais, mata o processo antes de cada operação de arquivo e confere pelo SHA-256 que nada se perdeu e que tudo volta.

### 🔎 Steps e comandos: sem travas silenciosas (2026-12-31)

- **gamelist.xml:** o nome, a descrição, o gênero e a imagem que já estavam no arquivo (seus ou do scraper) não são mais trocados pelos do DAT. `catver.ini` que não existe, ou sem gêneros, vira aviso.
- **Ports:** o launcher que você editou vai para os originais antes de ser gerado de novo, com um aviso; o que não mudou não é regravado.
- **Vídeos:** um aviso diz quais anexos (fontes) e faixas de dados do original não cabem no MP4.
- **Comprimir:** `a.cue` e `a.iso` davam no mesmo CHD e o segundo saía como "já existe"; agora é citado. Formatos não comprimidos e discos soltos na raiz também.
- **Comparar pastas:** olha o conteúdo, não só o nome; "mesmo nome, conteúdo diferente" é um grupo próprio. O relatório CSV lista cada arquivo.
- **`trash purge`** com o disco desligado dizia "Apagado"; agora diz o que não achou e que continua guardado (painel também).
- **Registro de DATs estragado** aparecia como "nenhum DAT baixado". Benchmark em que todos os modelos falham termina com erro.
- **`tools.<id>.path`** com um nome que não existe usava outro programa, sem avisar: agora para. `tools.ffmpeg.path` não é mais usado também como `ffprobe`.
- **Limites de tempo** configuráveis (0 = sem limite): `videos.timeout_min`, `compress.timeout_min`, `upscale.timeout_min`, `roms.igir_timeout_min`. `imaging.limits.time` acima de 300 s não tinha efeito.
- **Relatório de disco, pastas sem permissão e log que não pode ser gravado:** avisos no lugar do silêncio.

### 🗂️ Catálogo e painel: sem travas silenciosas (2026-12-31)

- **Varrer a pasta `Emulation` do EmuDeck** punha todos os jogos num sistema só ("roms"). Agora acha `Emulation/roms`.
- **`catalog diff`:** o mesmo arquivo grande saía como "outra versão" se só um dispositivo foi varrido com `--full`. Arquivo não lido também; agora sai em "não deu para comparar".
- **Arquivo com erro** é tentado de novo em toda varredura (antes o aviso sumia, e só `--rescan` relia).
- **`catalog.full_hash_max_mb: 0`** valia 1024. Agora vale o que a tela diz: só a impressão rápida.
- **Links** para pastas e arquivos são seguidos (jogos no SD), com proteção contra laços. Com o SD desligado, nada é removido do catálogo.
- **O que a varredura pula** é dito: extensões, pastas e links. Cartuchos do PICO-8 e faixas de áudio citadas num CUE/GDI passam a ser lidos. `!nome` em `catalog.ignore_dirs` e `ignore_extensions` lê um nome da lista padrão.
- **Painel:** a triagem avisa se o relatório é de outra pasta de imagens; a prévia diz o total e tem filtro por nome (parava em 500); o catálogo mostra "Só rápido" e varredura não terminada; o log diz quando há linhas mais antigas fora da tela.

### 🕹️ ROMs: nada some sem aviso (2026-12-31)

- **BIOS:** os steps 1 e 2 a deixavam de fora, e jogos de Neo Geo não abriam. Agora vai sempre, e o log avisa se um jogo precisa de uma BIOS que você não tem.
- **Clones:** quem só tinha o clone ficava sem jogo nenhum. Agora fica o melhor clone (oficial antes de hack, depois `roms.filter_regions`); com o principal na pasta, só ele vai.
- **O que ficou de fora:** o step 2 dizia só "concluído com sucesso". Agora lista no log e em `rom_manager-<data>.csv` cada arquivo não copiado e o motivo. Simular e auditar mostram os mesmos números.
- **Zips completos recusados:** o igir recusava o jogo se o DAT citasse uma ROM que ninguém tem (`nodump`), se o zip tivesse um arquivo a mais ou, em DATs como o do MAME, se não repetisse a BIOS.
- **Originais guardados** em `.emupipeline-original` dentro da pasta de ROMs voltavam para a biblioteca. Não são mais lidos.
- **`roms.organize_subfolders`** não fazia nada. Agora cria uma pasta por driver; vem desligada.
- **`igir.cache`** ficava na pasta de onde o programa era aberto. Agora fica em `<base_dir>/.cache`.
- **Validar e gamelist (steps 3 e 9):** dizem quantos arquivos não são `.zip`; o 9 cita os zips fora do DAT.
- **Ports (step 11):** com vários executáveis, a escolha é sempre a mesma, e o log diz qual foi e quais são os outros.

### 🔎 Nada é pulado em silêncio (2026-12-30)

- **Upscale, tamanho:** imagem com lado maior a partir de 640 px era pulada (quase toda capa). Agora só acima de 4K: `upscale.max_long_side`, padrão 3840, 0 = sem limite. Imagem quase de uma cor só também deixa de ser pulada; a triagem continua a apontá-la no relatório.
- **Upscale, simulação e auditoria:** diziam que tudo seria ampliado. Agora contam o que a execução real faz: puladas, pixel art e rede neural.
- **Todo step diz o que pulou:** quantos arquivos, por quê e qual opção muda isso. Se nada foi feito porque tudo foi pulado, é um aviso. Formatos e pastas não lidos (ocultas, links, abaixo de `scan.max_depth`) também aparecem.
- **Comprimir:** pasta de sistema sem formato, com imagens de disco dentro, é avisada em vez de ignorada.
- **Medir imagens ficou bem mais rápido** (triagem e upscale): contar as cores de uma imagem de 12 MP levava 32 s. `imaging.triage.pixel_art_max_colors` passa a aceitar até 4096.

### 🎮 Uso com EmuDeck (2026-12-29)

- **Comparar dois dispositivos:** `emupipeline catalog diff pc deck` mostra o que falta em cada um (com o espaço necessário), os jogos iguais com outro nome ou pasta, e os de mesmo nome em outro formato ou versão (ISO num lado, CHD no outro). A comparação é pelo conteúdo. `--system` limita a um sistema e `--csv` grava a lista inteira.
- **Comprimir, pastas do EmuDeck:** `gc`, `megacd`, `tg-cd`, `primehacks`, `pcfx`, `amigacd32` e as variantes japonesas eram puladas sem aviso (só `gamecube` e `segacd` valiam). O step agora usa a tabela de nomes do catálogo e os apelidos de `catalog.system_aliases`.
- **Comprimir, jogos de vários discos:** com `delete_original`, o `.m3u` continuava citando o `.cue` que saiu. Agora cita o disco comprimido, e listas que já estavam quebradas são consertadas. A lista anterior vai para a pasta de originais.
- **Organizar ROMs (step 2) nunca funcionava com o igir 5:** o comando usava `--prefer-regions` e `--threads`, que não existem; o igir recusava e o pipeline parava no step 2. Agora usa `--single --prefer-region` (só com `exclude_clones`), `--reader-threads` e `--writer-threads`, e um teste roda o igir de verdade no CI.
- **Organizar ROMs, `enable_igir: false`:** o step falhava por falta do igir mesmo desligado. Agora é pulado.
- **Mensagem de erro de programa externo:** se ele escreve o erro na saída normal (igir), o motivo aparece no log.
- **Configurações, seletor de pasta:** "Nova pasta" ou "Escolher" logo depois de digitar um caminho valiam para a pasta anterior. Os botões esperam a lista carregar.
- **README:** telas atuais do painel, com a principal no começo.

### 🛡️ Correções do lote N (2026-12-18)

- **Organizar imagens, exato vence aproximado:** um nome aproximado do próprio jogo passava na frente da imagem exata de um clone; com `fuzzy_action: report_only` o aproximado só era relatado e nada era colocado, e numa execução seguinte um aproximado substituía uma colocação exata. Agora o exato sempre vence; entre exatos (ou entre aproximados), a imagem do próprio jogo vence a do clone. Em `report_only`, todo aproximado é relatado e não tira a vez de quem coloca.
- **Restaurar depois de trocar de nome duas vezes:** `a.png` → `a.webp` (convert) e `a.webp` → `a.png` (upscale com saída PNG) na mesma execução; restaurá-la guardava em `restore-…` o `a.webp` de uma execução seguinte (ou um arquivo novo do usuário) sem `--replace-existing`. Agora esse nome não conta mais como saída da execução e fica onde está.
- **Imagem com `%` vinda de link simbólico:** o link físico da pasta temporária era do próprio link simbólico relativo (o step 5 cria assim), que lá ficava quebrado ou apontava para outro arquivo. Agora é do arquivo de verdade.
- **Painel, dois ao mesmo tempo:** dois `emupipeline --web` na mesma porta iniciados juntos passavam os dois. Agora o segundo sai com "porta … em uso".
- **Relatório KPI em auditoria/simulação:** contar os originais ligava o WAL e migrava um `state.db` antigo. Agora a leitura é só de leitura, em todo modo.

### 🛡️ Correções do lote K (2026-12-18)

- **Organizar imagens:** o nome da ROM de um clone (`sf2ce.png`) vencia a capa do próprio jogo por título e até trocava a capa certa já colocada. Agora a imagem do próprio jogo sempre vence a de um clone; a do clone só fica sem imagem própria. Registro antigo (sem a marca de clone): o DAT diz, pela origem registrada, se era clone.
- **Restaurar uma gravação no mesmo nome:** `mslug.mp4` recodificado no lugar (e imagens do normalize/presets) dava "Já existe, não sobrescrevi" mesmo sendo a saída intocada da execução. O manifesto agora guarda tamanho e data da saída nova; restaurar a guarda numa execução `restore-…` e devolve o original. Saída mudada depois continua conflito.
- **Restaurar uma cadeia na mesma execução:** `a.png` → `a.webp` e depois o `a.webp` ampliado no lugar: sem `--replace-existing` nada voltava; com ele voltavam `a.png` e o `a.webp` intermediário. Agora volta só o `a.png` (o `a.webp` atual vai para os originais `restore-…`).
- **Otimizar vídeos sem ffmpeg:** cada vídeo dava erro até o disjuntor parar o lote. Agora o step para no início, em todo modo, com a instrução de instalação.
- **Otimizar vídeos, Ctrl+C:** aparecia como `ERROR … ffmpeg falhou (255): … received signal 2`. Agora é "interrompido (Ctrl+C); o original ficou". O motivo de uma falha de verdade traz as últimas linhas inteiras do ffmpeg (antes, 300 caracteres cortados no meio da palavra).
- **Otimizar vídeos, desempenho:** a origem não é mais lida inteira só para procurar registros de outros steps enquanto o banco não tem nenhum.
- **Linha de comando:** `--skip 3,` (vírgula sobrando) é aceito; `--dry-run` com `--audit` e `--threads 0` saem com código 2 em vez de rodar calados. "chdman (chdman) não encontrado" virou "chdman não encontrado".
### 🛡️ Correções achadas rodando o programa (lote L, 2026-12-18)

- **Imagem com `%` no nome:** o ImageMagick troca `%d`/`%o`/`%x` pelo número da cena; `50%d off.png` fazia ele ler `500 off.png` (a imagem errada substituía a do usuário) e gravar num nome perdido. Agora nenhum caminho com `%` chega ao `magick`: a entrada vai por um link físico (ou cópia) com nome seguro numa pasta temporária, e a saída é gravada lá e movida para o destino. O temporário ao lado do arquivo troca `%` por `_`.
- **Auditoria com nome latin-1:** `--audit` com um arquivo cujo nome não é UTF-8 fazia a execução terminar com `UnicodeEncodeError` ao gravar `audit_report.json`/`.html`. Agora o nome aparece como `\xe9` nos relatórios, e uma falha ao gravar relatório vira aviso no log.
- **Validar ROMs com nome latin-1:** um zip com nome que não é UTF-8 derrubava o step 2 ao gravar `validation_report.txt`. Agora o nome vai com os bytes do disco.
- **Log com nome latin-1:** o terminal e o `pipeline.log` mostravam `--- Logging error ---` com um traceback e perdiam a linha. Agora o nome aparece como `\xe9` no terminal, no log de texto e no log JSON.
- **`roms.filter_regions`:** o texto era dividido por vírgula direto em argumentos do igir (`USA,--output,/` virava opção). Agora só aceita códigos de região com 2 a 5 letras separados por vírgula; espaços, vírgulas sobrando e minúsculas são arrumados (`WORLD, usa,` → `WORLD,USA`).
- **Catálogo com bind mount ou subvolume btrfs:** a chave do volume era UUID + caminho relativo ao ponto de montagem; `/mnt/sd` e um bind de `/mnt/sd/roms`, ou `/home/x` e `/x` num btrfs do Fedora, tinham a mesma chave, e a varredura de um apagava as linhas do outro. Agora a chave inclui a pasta montada do sistema de arquivos (FSROOT do `findmnt`). Volumes já catalogados passam para a chave nova na próxima varredura sem perder as linhas (montagem na raiz do sistema de arquivos, ou a mesma pasta da última varredura).
- **Relatório KPI (step 10):** os originais guardados em `.emupipeline-original/` não entravam na conta de disco, e um arquivo apagado durante a contagem derrubava o step. Agora há uma linha "Originais (.emupipeline-original)" (a mesma contagem do `emupipeline trash list`), e arquivo que some ou não abre fica de fora.
- **`dats status` com registro estragado:** uma linha do `dats.lock.json` sem `path` (ou que não é um registro) fazia o comando imprimir só `✗ path` e sair com 2. Agora a linha aparece como `inválido`, com o motivo e como resolver (`emupipeline dats fetch` a substitui), e as outras continuam conferidas.
- **`dats fetch` sem espaço:** o espaço só era conferido depois de baixar e de descompactar (até 2 GB, no caso do MAME) na pasta dos DATs. Agora confere antes de baixar (tamanho anunciado pela release; arquivo do repositório: a reserva de 1 GB) e antes de descompactar (tamanho declarado no zip).
- **`upscale-bench`:** ignorava `upscale.gpu_id` e `upscale.threads` (media outra GPU e outras threads que o step 7 usa) e, quando o upscayl-bin falhava, mostrava o stdout (só andamento) em vez do erro, que vai no stderr. Agora monta o comando com as mesmas opções do step e mostra o stderr.
### 🛡️ Correções achadas rodando o programa (lote M, 2026-12-18)

- **Disjuntor por step:** `safety.breaker.steps` aceitava qualquer JSON e o step quebrava ao rodar (`int("x")`). Agora só aceita ids de step conhecidos e as chaves do disjuntor (`enabled`, `max_consecutive_errors`, `max_error_ratio`, `min_errors`), com os mesmos limites; o resto é recusado campo a campo (422 no painel).
- **Painel numa porta ocupada:** `--web` mostrava o endereço com o token e abria o navegador antes de abrir a porta, e depois saía com `[Errno 98] address already in use` (código 3); a página aberta caía no OUTRO painel. Agora a porta é aberta primeiro (o mesmo socket vai para o uvicorn, sem janela de corrida); ocupada, sai com 2 e `porta N em uso; use --port N+1`, sem endereço nem navegador.
- **Catálogo, sistema de pasta Latin-1:** a pasta `Jogos Pok\xe9mon` (nome que não é UTF-8) virava o sistema `jogospok\xe9mon`, com o código de escape no `scan`, no `status` e no painel. Agora o nome é lido como cp1252 (ou Latin-1, se algum byte não existe no cp1252) antes de virar sistema: `jogospokémon`. Nomes UTF-8 não mudam; um apelido do config com `é` casa com a pasta. Sistemas já gravados com `\xe9` mudam na próxima varredura.
- **Economia do WebP com links do step 5:** com `images.mode: symlink`, o "antes" do step 6 seguia o link até o PNG da caixa de entrada e o resumo mostrava `−62%` quando quase nada saiu do disco. Agora um link trocado por arquivo conta 0 bytes antes (o PNG da caixa continua lá) e o relatório por arquivo diz `era link: nada liberado`; vale também para upscale, presets e normalizar.
- **Painel depois de Cancelar:** o arquivo que terminava depois do Cancelar não entrava no andamento (`/api/status` dizia 1 otimizado, a linha do tempo e o log diziam 2): o aviso ao painel sai no máximo a cada segundo e só era forçado quando todos terminavam. Agora o fim do lote sempre publica as contagens finais.
- **`--check-env` e o painel concordam:** o upscayl aparecia como ⚠️ (opcional) enquanto o card do step 7 dizia que ele é necessário. Agora os dois leem `ToolSpec.needed_by`: a linha diz quais steps não rodam sem a ferramenta (`o step 7 não roda sem ele; fora do pipeline automático`), "opcional" só para o que nenhum step exige, e o painel mostra `precisa: step 7`. O código de saída continua valendo para o pipeline automático.

### 🛡️ Correções achadas rodando o programa (lote J, 2026-12-17)

- **Organizar imagens:** com `sf2.png` e a capa do clone `Street Fighter II' - Champion Edition.png` na caixa de entrada, `sf2.png` na biblioteca ficava com a capa do clone (todo exato empatava e decidia a ordem alfabética do caminho). Agora o nome da ROM vence o título, o título vence o aproximado, e a imagem do próprio jogo vence a de um clone; uma capa de clone já colocada é trocada pela do jogo na próxima execução.
- **Restaurar uma execução de vídeos/imagens:** `kof97.avi` voltava e o `kof97.mp4` gravado pela execução ficava ao lado (o optimize seguinte pulava os dois). O manifesto agora guarda a saída com outro nome (`replaced_by`: caminho, tamanho e data); restaurar a guarda numa execução `restore-…` antes de devolver o original, se ela ainda for o arquivo gravado. Saída mudada depois vira conflito (nada é apagado; `--replace-existing` a guarda). Terminal e painel dizem quais saídas saíram. Manifestos antigos restauram como antes.
- **Catálogo com nomes Latin-1:** `catalog scan` de uma pasta com nome que não é UTF-8 quebrava (o SQLite recusa surrogates), e arquivos assim eram pulados ("renomeie"). Agora o nome vai com os bytes originais (BLOB na mesma coluna, sem mudar o schema), a varredura seguinte acha a mesma linha, faixas Latin-1 citadas no `.cue` são ligadas, e `devices`/`status` mostram `\xe9`.

### 🛡️ Painel em rede e instalação de ferramentas (2026-12-17)

- **Instalar como administrador pelo painel:** a recusa só olhava o próprio interpretador e o pacote; um venv do root dentro da home do usuário passava, e bastava renomeá-lo para o `pkexec` rodar outro Python como root. Agora cada pasta até `/` (do interpretador, do pacote e de cada entrada do `sys.path` antes dele) precisa ser do root e não gravável pelo usuário, e o comando elevado roda com `python -I`.
- **Painel na rede pelo nome:** `http://Gaming-PC:8765` dava 400 (o navegador manda o nome em minúsculas e a lista guardava `Gaming-PC`); `<nome>.local` não era aceito; só o IP da rota padrão entrava (a VPN, o segundo cabo e os IPv6 não). Agora os nomes ficam em minúsculas, com `<nome>.local`, e entram os endereços de todas as interfaces.
- **Dois painéis na rede no mesmo computador:** o cookie do token tinha o mesmo nome em todas as portas e só a primeira cópia era lida; abrir o segundo painel derrubava o primeiro com 401. Agora o cookie é `emupipeline_token_<porta>` e vale qualquer cópia certa. Quem estava com o painel aberto precisa abrir de novo o endereço com o token.
- **Redirecionamento do token:** `//outro.site/x?token=…` mandava o navegador para outro site depois de trocar o token pelo cookie. Agora o destino é sempre um caminho do próprio painel.
- **Painel na rede reiniciado:** a página aberta ficava em "SERVIDOR OFFLINE" para sempre (o token antigo dá 401 e o navegador desiste da conexão). Agora um aviso fixo manda abrir o endereço novo mostrado no terminal, e a página tenta de novo sozinha (com espera crescente); depois de uma resposta de erro do servidor também.
- **Instalação de ferramenta que falha no fim:** a mensagem dizia "a versão anterior continua em uso", mas reinstalar a mesma versão já tinha apagado a pasta anterior; voltar a uma versão guardada e falhar apagava essa pasta; e o `tools.lock.json` ficava com a versão desfeita. Agora a pasta anterior só é apagada depois de a nova estar ativa (e volta se falhar), e o lock volta ao que era.
### 🛡️ Regressões do ciclo anterior (2026-12-17)

- **Split de DAT:** o step 1 mandava para a pasta de originais todo `*.dat` de `paths.output_dats` que não tinha gerado, inclusive o DAT mestre e DATs seus. Agora só sai o que ele mesmo gerou antes (lista em `.emupipeline-dat-split.json`); sem a lista, nada sai. O config recusa `paths.dat_file` dentro de `paths.output_dats`.
- **Biblioteca de versão anterior:** uma imagem já convertida para WebP (e ampliada, com preset) voltava como PNG no step 5 e o step 6 trocava o WebP pronto por uma conversão do original. Agora o registro antigo conta como inalterado quando o arquivo existe em outro formato, e um WebP que decodifica sem registro nenhum fica (o PNG vai para os originais).
- **Config que deixou de carregar:** `compare.output_dir` era conferida contra as pastas da biblioteca mesmo com `compare.copy_common` desligado; um `paths.output_roms` igual a `<base>/output` fazia todo comando sair com 2 (até `trash restore`). Agora só com `copy_common` ligado.
- **Pasta de comparação antiga:** a pasta de saída feita pela versão anterior (sem a marca) era recusada para sempre. Agora é assumida se só tem arquivos com os nomes que serão copiados de novo; simular e auditar avisam quando ela seria recusada.
- **Pasta de originais:** a linha do manifesto agora vem antes de mover o arquivo (um kill no meio deixava um original sem registro); um move que falha cancela a linha.
- **Vídeos:** gravar no lugar não lê mais o vídeo novo inteiro para calcular hash quando não há registro a herdar.
- **Temporários da versão anterior:** `game.partial.chd` e `.tmp_<nome>_xxxxxxxx` que sobraram de uma execução interrompida agora saem (com mais de 1 h, só com o nome exato de um arquivo que o step grava, só na pasta dele).
- **Nomes que não são UTF-8 (latin-1):** não derrubam mais o registro de colocações do step 5, o CSV por arquivo, o `unmatched_images.txt`, nem o terminal (`trash restore` movia os arquivos e quebrava ao imprimir); no terminal os bytes aparecem como `\xe9`.
### 🧪 Fluxos com o programa de verdade (2026-12-17)

- **Normalizar com imagens em link:** com `images.mode: symlink` (step 5), o step 16 quebrava com `ValueError` em todos os modos. Agora a pasta de mídia é a do link (o alvo não é seguido nem alterado).
- **ImageMagick e upscayl obrigatórios (D13):** sem o `magick`, os steps de imagem (6, 7, 13, 15, 16) param no início, em todo modo, com uma linha de erro e a instrução de instalação; antes a simulação dizia sucesso e a execução real tentava cada arquivo até o disjuntor. `--check-env`, o painel (ferramentas que faltam) e `/api/steps` agora contam os dois como obrigatórios. A mensagem não tem mais espaço duplo.
- **Comprimir sem a ferramenta:** sem o `chdman` (ou `dolphin-tool`, `maxcso`), o step 12 avisava "Pulando sistema", dizia "Nenhuma ROM para comprimir." e terminava com sucesso. Agora, se há ROMs que precisam da ferramenta que falta, o step para antes de qualquer arquivo com erro e a instrução de instalação.
- **Cancelar no painel para o step em andamento:** antes, o pedido só valia entre um step e outro (um upscale de horas ia até o fim). Agora o step recebe o pedido: não começa arquivos novos, os que estão em andamento terminam e ficam como estão, e o step termina como cancelado com as contagens do que terminou.
- **gamelist.xml sem mudança:** o step 9 regravava o arquivo e guardava uma cópia na pasta de originais a cada execução, mesmo sem nada novo. Agora, se o resultado é igual ao arquivo atual, nada é gravado nem guardado.
- **`<path>` do gamelist.xml:** era relativo à pasta acima das ROMs (`./roms/sf2.zip`) enquanto o `<image>` era relativo à pasta do gamelist; com o gamelist na pasta das ROMs, o ES não achava os jogos. Agora os dois são relativos à pasta do gamelist (`./sf2.zip`); fora dela, caminho completo. Um jogo gravado com o caminho antigo é reconhecido e mantém favoritos, contagem de partidas etc.
- **Vídeos: simular e auditar contam como a execução real:** o step 8 só lia o codec atual (ffprobe) no modo normal; simular e auditar contavam como "reencodaria" os vídeos que já estão no codec alvo. A leitura do codec (só leitura) agora acontece em todo modo.
- **Ctrl+C no terminal:** `emupipeline` (menu, `--pipeline`, `--step`) saía com código 0, como se tivesse dado certo. Agora sai com 130, como `catalog` e `tools`.
- **Opções do terminal conferidas:** `--skip abc` dava traceback, `--skip 99` era ignorado, `--skip` sem `--pipeline` abria o menu e `--step 1 --pipeline` rodava o pipeline inteiro. Agora cada caso para com uma mensagem clara e código 2: `--skip` só com `--pipeline` e só com números de steps do pipeline; `--step` só com um step que existe; `--pipeline`, `--step` e `--web` não se misturam.
- **Configurações com o número certo de cada step:** a tela dizia "Comparar (step 9)" (é o 4) e "Ports (step 10)" (é o 11). Um teste confere cada "step N" das descrições contra o menu.
- **Mensagem do disjuntor:** contava no momento do disparo ("3 erros em 3 arquivos tentados … 0 não processados") enquanto o resumo mostrava 4 erros. Agora diz quando parou e as contagens do fim: "parou depois de …. No fim: 4 erro(s) em 4 arquivo(s) tentados; nenhum arquivo ficou sem começar".
- **Abrir pasta sem o xdg-open:** o painel mostrava `[Errno 2] No such file or directory: 'xdg-open'`. Agora diz que falta o `xdg-open` (pacote `xdg-utils`), o comando para instalar e o caminho da pasta.
- **Comparar sem pastas:** a mensagem pedia para "passar dir_a/dir_b como parâmetros", o que nenhuma interface faz. Agora diz para configurar `compare.source_a` e `compare.source_b` (Configurações ou `emupipeline config set`).
- **`catalog` sem nada configurado:** `catalog status` (e init, devices…) sem `--db` nem configuração saía com código 1; agora sai com 2, como os outros casos de "nada configurado".

### 🔁 Não processar duas vezes, de verdade (2026-12-16)

- **Upscale depois de outro step:** o registro do que já foi feito era pelo conteúdo; um preset, o normalize ou o convert mudavam a imagem ampliada e o próximo upscale a ampliava de novo. Agora o conteúdo novo herda os registros do anterior (linhagem). O upscale também não amplia de novo o que já ampliou com outra escala ou modelo: para isso, restaure o original.
- **Normalize ↔ convert:** o logo em PNG (transparência) virava WebP e o próximo normalize o refazia (perda a cada execução). O WebP agora conta como normalizado.
- **Kill no meio:** o registro é gravado antes de a saída tomar o lugar do anterior; um erro ou kill entre os dois não faz ampliar 2× → 4×.
- **metrics.json:** arquivos processados não somam mais as classes da triagem (small, blurry…) nem os que já estavam prontos (`already_done`, `up_to_date`, `no_profile`, `already_converted`, agora pulados).
- **Steps em processos:** cada arquivo ia para uma pasta de originais com outro `run_id`; agora todos ficam na mesma execução e `trash restore <run_id>` acha tudo.

### 🛡️ Auditoria: catálogo, configuração e terminal (2026-12-16)

- **Catálogo, uma varredura por vez:** duas varreduras do mesmo `catalog.db` ao mesmo tempo (terminal e painel) apagavam as linhas uma da outra. Agora a segunda é recusada com uma mensagem clara (código 2); o lock fica em `<catalog.db>.lock`.
- **Catálogo, FIFO na pasta:** um FIFO, soquete ou dispositivo no meio das ROMs travava `catalog scan` para sempre. Só arquivos comuns são lidos; o resto conta como ignorado.
- **Catálogo, pasta vazia:** varrer uma pasta de rede desmontada (raiz vazia) apagava do catálogo todo o volume. Com zero arquivos vistos num volume que já tinha arquivos, nada é removido e aparece um aviso.
- **DAT com título repetido:** com o cache do DAT, um título limpo (ex.: `Tetris (USA)` e `Tetris (Japan)`) podia apontar para outro jogo do que na primeira leitura do XML. Agora o cache devolve os jogos na ordem do DAT e, entre dois parents com o mesmo título, vence o primeiro do DAT (um parent continua vencendo um clone).
- **Banco de configurações estragado:** se `settings.db` não for um banco SQLite (ou estiver travado), `emupipeline config` mostrava `cannot rollback - no transaction is active` e um traceback. Agora aparece o erro real e o caminho do banco, com código 2.
- **`trash` e `--check-env` sem configuração:** `emupipeline trash list|restore|purge` e `emupipeline --check-env` mostravam um traceback quando nada estava configurado. Agora dizem onde configurar (ou quais campos estão inválidos) e saem com código 2.
- **Catálogo com configuração inválida:** `emupipeline catalog` ignorava em silêncio uma configuração inválida (e um `EMUPIPELINE_CONFIG` apontando para arquivo inexistente) e seguia com os padrões. Agora mostra os campos recusados e sai com código 2. Sem configuração nenhuma continua como antes (`--db` obrigatório). O cache do DAT, com configuração inválida, avisa que vai ler o DAT sem cache.
- **Programas externos sem stdin:** `catalog scan` podia parar para sempre num `.7z` com cabeçalho criptografado, porque o `7z` pedia a senha no terminal. Nenhum programa externo herda mais o stdin (recebe `/dev/null`).
### 🛡️ Segurança dos arquivos do usuário: auditoria do núcleo (2026-12-16)

- **Pasta de originais:** o original só sai do lugar depois de registrado no índice; se a linha do manifesto não pode ser gravada, o arquivo volta para onde estava. Nome de arquivo que não é UTF-8 (ex.: `Pokémon.png` em latin-1) agora é registrado e restaurado (antes o arquivo sumia da lista e, numa gravação no lugar, a versão nova também se perdia).
- **Manifesto danificado:** uma linha cortada ou estragada é pulada e contada (`trash list`, `trash restore` e o painel mostram quantas), em vez de quebrar list/restore/purge de todas as execuções. Uma linha cortada por queda de energia não gruda mais na próxima.
- **Comparar pastas:** `compare.output_dir` (apagada e recriada) não pode mais ser, conter nem ficar dentro de uma pasta com arquivos do usuário (`paths.images`, ROMs, vídeos, caixa de entrada, `compare.source_a/b`, `compress.output_dir`, ports): o config recusa campo a campo. Antes, apontar para a biblioteca apagava tudo sem ir para a pasta de originais. O step só troca uma pasta que ele mesmo criou (arquivo oculto `.emupipeline-folder`) ou vazia; uma pasta antiga com arquivos para o step com erro e nada é apagado (esvazie-a uma vez).
- **Permissões:** gravar no lugar (WebP, upscale, preset, vídeo…) deixava todo arquivo com modo 0600 (só o dono lê; outro usuário, Samba ou o ES-DE de outra conta não abriam). Agora o arquivo substituído mantém o modo que tinha e um arquivo novo segue o umask.
- **Temporários antigos:** a limpeza de parciais apagava para sempre, em toda a árvore de vídeos e ROMs, qualquer `*.partial.*` ou `.tmp_*` com mais de 1 h (ex.: um `Game (Disc 1).partial.iso` seu). Agora os temporários do programa têm um nome só dele (`.emupipeline-partial-…`, oculto) e só esses são limpos, só nas pastas em que o step grava.
- **Nomes longos:** um arquivo com nome válido perto do limite de 255 bytes não podia ser gravado no lugar (o nome do temporário passava do limite: `File name too long`). Agora o temporário encurta o nome em bytes, sem partir caractere, e mantém a extensão.
- **Banco de estado entre processos:** dois processos abrindo um `state.db` novo ao mesmo tempo (ex.: painel e terminal) podiam falhar com `table ... already exists` ou `database is locked`. A migração agora roda numa transação de escrita e relê a versão lá dentro; a troca para WAL tenta de novo enquanto o banco está ocupado.
- **Restaurar:** um arquivo que dá erro vai para `failed` com o motivo e os outros continuam voltando; o terminal mostra cada falha e sai com código 1, o painel devolve a lista e um erro de disco vira uma mensagem clara (500).
### 🛡️ Painel web: auditoria de segurança e concorrência (2026-12-17)

- **Painel na rede (`--host`):** o endereço impresso traz um token novo a cada execução (`?token=…`), trocado por um cookie HttpOnly/SameSite=Strict; sem ele a API responde 401. O `Host` só aceita os nomes e endereços desta máquina (bloqueia DNS rebinding). No `127.0.0.1` nada muda.
- **Instalar no sistema pelo painel:** recusado quando o Python, o pacote ou o binário podem ser alterados pelo usuário (rodariam como root); use "Este usuário" ou `sudo emupipeline tools install … --prefix system` no terminal.
- **Binário do PyInstaller:** benchmark, catálogo, DATs, pacote e instalação de ferramentas voltam a funcionar pelo painel (sem `-m emupipeline`).
- **Salvar as Configurações durante uma execução** não muda mais os presets nem os limites do ImageMagick dela (os workers de `run_parallel` ainda pendem de um ajuste no `processor`).
- **Restaurar/apagar originais** ocupa o painel (nada começa no meio); aplicar config novo roda sob a mesma trava.
- **Cancelar logo após iniciar** um comando ou instalação para o processo assim que ele nasce; o evento "running" sai antes do fim.
- **Prévia:** o cache só serve par antes/depois inteiro e poda par a par.
- **Seletor de pasta:** caminho longo demais ou `~usuario` inexistente dá 400, não 500.
### 🧰 Revisão dos steps (2026-12-17)

- **Organize + convert:** a mesma imagem não é colocada nem convertida de novo a cada execução; uma imagem trocada na caixa de entrada chega à biblioteca (antes ia para a lixeira).
- **gamelist.xml:** favoritos, contagem de partidas e campos do scraper do ES-DE são mantidos; o anterior vai para `.emupipeline-original/`. A imagem é achada também com `organization_mode: flat`, em clones e em `.jpeg`/`.gif`.
- **DAT split:** DATs de execuções anteriores (driver sem jogos, BIOS desligado, split desligado) saem da pasta e não chegam mais ao igir.
- **Compress:** `.img`, `.mdf`, `.pbp` e `.cdi` (que o chdman não lê) são pulados sem erro e sem disparar o disjuntor; ISO de PS2 vira CHD com `createdvd`; faixas de CUE/GDI com espaços (com ou sem aspas) são reconhecidas.
- **Optimize:** todas as faixas de vídeo, áudio e legenda vão para o MP4 (antes só uma de cada; a 2ª faixa de áudio sumia). A conferência compara quantos streams de cada tipo a saída tem com a origem e reprova se faltar ou sobrar.
- **Ports:** `.AppImage` passa a ser achado; o `Exec=` do `.desktop` segue a especificação (`100%_Orange_Juice`, `$`, aspas e crase no nome não quebram mais o atalho).
### 🧰 Ferramentas, DATs e pacotes: auditoria (2026-12-17)

- **Downloads:** só HTTPS também nos redirecionamentos; o token do GitHub não segue para outro endereço. Download menor que o anunciado, conexão cortada ou Ctrl-C não deixam `.part` nem arquivo pela metade.
- **Instalação:** o programa novo roda antes de virar o `current`; se não funcionar, nada muda e a versão anterior continua. Se o registro falhar, `current` volta para a anterior.
- **`tools update`:** mesma versão com outro arquivo (ex.: ffmpeg master-latest) é instalada de novo. Uma versão mais nova que a testada (instalada com `--latest`) é mantida; `--force` volta para a testada.
- **`archive verify`:** acusa arquivos a mais com nome oculto, link simbólico no lugar de um arquivo (ou numa pasta) e `SHA256SUMS` diferente do manifesto.
- **`archive pack`:** link simbólico nas pastas de downloads ou de DATs não entra no pacote (levaria um arquivo de fora); ele é pulado e aparece no resumo.
- **Versão mostrada:** depois de atualizar, a versão nova aparece (o cache não confunde arquivos com a mesma data).
### 🖥️ Rodada de correções da interface 3 (2026-12-17)

- **Relatórios isolados:** `/api/reports/<nome>` serve só `.csv`, `.json`, `.html`, `.txt` e `.log` (os outros não aparecem na lista e dão 404), com uma CSP própria (`sandbox`, sem script e sem acesso ao painel). O `<style>` dos relatórios volta a valer.
- **Triagem:** o HTML traz miniaturas pequenas (lado maior 160 px, até 300) embutidas; abre igual pelo painel e pelo disco (antes usava `file://`, bloqueado no painel).
- **Configurações:** erro sem campo (`(config)`, nome desconhecido) aparece num aviso no topo, em vez de quebrar a tela; erros de grupo (`imaging`) e de dentro de um campo (`tools.<id>.path`, `imaging.presets.<nome>`) aparecem junto dele. Um 409 (outra aba gravou) relê a versão nova e mantém suas mudanças por cima; revise e grave de novo. JSON pela metade continua na caixa (e conta como mudança). Clique duplo em "restaurar" grava uma versão só.
- **Painel:** clique duplo em "Instalar" manda um pedido só; a falha geral de uma execução (ex.: biblioteca em uso) aparece no Andamento; uma recusa ao Executar não apaga o log anterior, e Executar fica desligado durante instalação ou comando; reabrir o diálogo de um comando que roda não apaga a saída dele.
- **Diálogos:** o seletor de pasta recebe o foco e o devolve a quem abriu; Tab não sai do diálogo aberto; "faltam ferramentas" devolve o foco ao Executar.

### 🗂️ Catálogo: nomes do Batocera/RetroBat e curingas (2026-12-13)

- **Pastas do Batocera e do RetroBat:** `wswan`, `wswanc`, `amiga500`, `amiga1200` e `amiga4000` passam a ser reconhecidas (conferido nos `es_systems` dos dois projetos). Os demais nomes deles já coincidiam com os do ES-DE.
- **Curingas nas listas de ignorar:** `catalog.ignore_dirs` aceita `*` e `?` (ex.: `Hacks*`). O campo novo `catalog.ignore_files` recebe padrões de nome de arquivo (ex.: `*(Beta)*`, `*[BIOS]*`). Colchetes são texto, não curinga; maiúsculas não importam. Nomes sem curinga funcionam como antes.

---

## [5.0.0] — 2026-12-12

### 🔍 Rodada de qualidade 2 (2026-12-10)

Três revisões independentes (o próprio PR, módulos ainda não auditados e a interface) e checagem no navegador.

**Arquivos do usuário e segurança**
- **Organize:** um DAT com `../../fora` fazia a imagem ser gravada fora da biblioteca; nome com `/`, `\` ou `..` agora é pulado.
- **Ports:** o `autorun.sh` é montado com `shlex`. Uma pasta chamada `Jogo $(comando)` executava o comando ao abrir o jogo. Gamemode e MangoHud viravam um nome só, e o executável era procurado no PATH.
- **Archive verify:** caminhos do manifesto que saem do pacote são acusados; arquivos a mais também.
- **`trash purge`:** recusa idade negativa ou `nan` (que apagava tudo).
- **`dats fetch`:** baixar de novo conserta um DAT corrompido; o arquivo no lugar sempre vai para `versions/`; um lock ilegível não é reescrito.
- **optimize/normalize:** `intro.avi`/`intro.mp4` e `mario.jpg`/`mario.png` (logo) não se sobrescrevem.
- **Configuração:** `$VAR` nos caminhos é expandido antes de juntar ao `base_dir`.
- **gamelist.xml:** `<name>` (antes `<n>`, sem nome no ES-DE); imagens fora da pasta do gamelist não quebram mais.

**Catálogo**
- Nome de arquivo que não é UTF-8, zip com nome inválido ou pasta ilegível não derrubam mais a varredura; uma pasta ilegível não apaga do catálogo os jogos dela.
- Índice novo (esquema 2, migração automática): 2ª varredura de 10 mil arquivos 9,6 s → 0,23 s.

**Painel**
- A confirmação de "Executar de verdade" usa a config de agora (depois de ligar `delete_original`, dizia que nada seria apagado).
- O plano de instalação revisto é o que se instala (destino e versão).
- Diálogos pelo teclado: foco entra, Esc fecha, foco volta; Tab nas Configurações vai ao próximo campo.
- Cliques duplos, respostas antigas da prévia e estado dos comandos depois de recarregar a página.
- Cancelar para com SIGINT primeiro (a limpeza roda); processo de root não aparece como "cancelado"; o benchmark escreve sem buffer.
- Triagem: no máximo 100 grupos de duplicadas por vez.
- Espaço em disco: o que o temporário já gravou não conta duas vezes.

### 🔍 Auditoria: falhas, segurança e desempenho (2026-12-10)

**Arquivos do usuário**
- **Restaurar trazia a versão errada.** Um arquivo guardado duas vezes na mesma execução (preset e depois upscale) voltava como a versão do meio. Agora volta a primeira; as intermediárias ficam guardadas e aparecem como "versões intermediárias".
- **Jogos com várias faixas** (`Game (Track 2).bin` citado por um CUE/GDI) não são mais comprimidos faixa por faixa.
- **CSO/ZSO com `delete_original`** é descomprimido e comparado com a ISO antes de ela sair (o cabeçalho não bastava).
- **Espaço em disco com gravações em paralelo**: cada gravação reserva o que vai gravar; as outras descontam.
- **Queda de energia**: o arquivo novo vai para o disco (`fsync`) antes de tomar o lugar do antigo.
- A limpeza de parciais antigos não entra mais na pasta de originais.
- Dois arquivos com o mesmo destino (`sf2.png` e `sf2.jpg` → `sf2.webp`): um é pulado com aviso, em vez de um sobrescrever o outro.
- **DAT**: o nome exato da ROM ("Tetris (Tengen)", "mahjong_game") é procurado como está; antes podia cair em outro jogo.
- Simular não migra o `state.db`; o DAT e o `metrics.json` vêm do config da execução.

**Painel**
- Uma tarefa por vez de verdade (steps, ferramentas, comandos): instalar ferramentas no meio de um comando agora é recusado.
- **Cancelar** vale também para comandos e instalação de ferramentas (senha esquecida, download parado).
- Prévia de preset atualiza quando o preset muda; prévia e miniatura nunca ficam pela metade no cache.
- Outra página não consegue ler a API do painel (`Sec-Fetch-Site`): uma imagem de outro site rodava o ImageMagick à vontade.
- Caminho com byte NUL: erro 400 em vez de 500.
- Configurações cabem numa tela de celular (o menu vira uma faixa no topo).
- **Comando ou instalação calados por tempo demais são encerrados** (60 min sem saída para comandos, 20 min para instalação: janela de senha esquecida, download parado). O limite é por silêncio, não pelo tempo total; a varredura do catálogo escreve o andamento pelo menos a cada minuto.

**Downloads**
- Download que passa do tamanho anunciado (+10%) é interrompido.
- `.tar` com links encadeados é recusado em qualquer versão do Python.

**Desempenho**
- **Cada imagem é lida uma vez para o hash**, não 2–3: durante o processamento de um arquivo, o SHA-256 do mesmo conteúdo é lembrado (`hashing.remember`, chave volume+inode+tamanho+mtime: qualquer mudança lê de novo).
- Busca aproximada no DAT ~6× mais rápida (300 buscas em 20 mil títulos: 8,0 s → 1,25 s; resultados idênticos).
- O hash de `is_done`/`mark_done` é calculado fora da trava do banco (as threads não esperam umas pelas outras).
- Eventos ao vivo (SSE): custo proporcional ao que é novo, não ao buffer inteiro.
- Log do painel e saída de comandos entram em lote, uma vez por quadro de tela; a saída de comandos tem limite de tamanho.

### 🧱 Débitos técnicos (2026-12-10)

- **`main` e PRs (D26).** A branch `main` passa a ser o ponto estável; cada entrega chega por pull request e só o dono faz o merge.
- **Testes de navegador no CI.** O CI não instalava o Playwright, e os testes do painel num navegador de verdade eram pulados em toda execução. Agora o job de integração instala o Playwright (versão fixa) com o Chromium e falha se ele faltar; todo script de navegador precisa de um teste que o rode.

### 📦 DATs da internet e pacote de backup — ordem de serviço EVS-WO-008

Registro em [`docs/DECISIONS.md`](docs/DECISIONS.md) (D25).

- **`emupipeline dats`** (`list`, `fetch`, `status`, `check`): baixa DATs do FBNeo, libretro e MAME; confere que é DAT; guarda as versões antigas em `versions/`; registra em `dats.lock.json`. `paths.dats_dir` escolhe a pasta (padrão `<base>/dats`).
- **`emupipeline archive pack|verify`**: reúne ferramentas e DATs baixados numa pasta com `MANIFEST.json`, `SHA256SUMS` e README; confere antes e depois. Nada é enviado a lugar nenhum.
- **Painel.** Cartão "DATs da internet": baixar (fonte, nomes ou trecho do nome), ver o estado de cada DAT (ok, alterado, ausente) e empacotar (com "só mostrar o que entraria" ligado por padrão). Roda os mesmos comandos do terminal.
- **Mutação.** `dats/store.py` e `archive/pack.py` entram no teste de mutação.

### 🛡️ Correções do relatório de falhas (grupo 1)

- **Chave desconhecida.** Toda seção da configuração recusa chave com erro de digitação, com "você quis dizer …?" (antes só `scan`, `normalize` e `tools`).
- **`--reverify`.** O texto diz só o que o código faz: step 12 (CHD/RVZ/CSO).
- **Uma execução por vez, entre processos.** Execução real, restaurar e apagar originais seguram um `flock` em `<base>/.emupipeline/run.lock`; o segundo processo para e diz quem segura (PID, o quê, desde quando). Simular e auditar não precisam.
- **Sem espaço, não grava.** Os steps que gravam no lugar conferem o espaço antes de cada arquivo e param se não sobrar 1 GB depois (`core/space.py`). A simulação e a auditoria mostram a estimativa.

- **Escolher pastas e arquivos pela tela.** O seletor das Configurações agora escolhe também arquivos (DAT, catver.ini, gamelist.xml, catalog.db marcam `kind: file` no schema), cria pasta nova, mostra atalhos para a home e para cartões SD e discos montados, aceita um caminho digitado e mostra ocultos sob pedido. Os campos de texto que guardam pasta (`compare.source_a/b`, `compare.output_dir`, `compress.output_dir`) ganharam o seletor, e a importação de DAT do catálogo escolhe o arquivo. Antes, os campos de arquivo recebiam uma pasta.
- **Mutação.** `core/space`, `core/runlock` e os módulos do painel que mudam ou mostram arquivos (`originals_api`, `command_jobs`, `triage_view`, `settings_api`) entram no teste de mutação. Apareceu um erro de português ("pasta não encontrado") e várias respostas sem teste de conteúdo exato.
- **Ordens de serviço.** Cada OS ganha `## Resumo (pt-BR)` no topo (um teste confere).

### 🖥️ Tudo pelo painel — ordem de serviço EVS-WO-007

Decisão do dono; registro em [`docs/DECISIONS.md`](docs/DECISIONS.md) (D24). Uma linha por tarefa:

- **T0 — Originais.** Cartão que lista as execuções com arquivos guardados, restaura (simula e confirma; não troca arquivo existente sem você aceitar) e apaga de vez por idade (mostra o espaço; zero dia exige confirmação própria).
- **T1 — Reverificar.** Opção "Conferir de novo os CHD/RVZ/CSO (step 12)" (`--reverify`), desligada a cada abertura.
- **T2 — Benchmark do upscale.** `emupipeline upscale-bench` com formulário e saída ao vivo.
- **T3 — Triagem com miniaturas.** Duplicadas, vazias, borradas e pequenas, com miniaturas servidas pelo painel (a CSP bloqueava o `file://` do relatório HTML).
- **T4 — Catálogo.** Resumo (volumes, DATs, % identificado por sistema), varredura com seletor de pasta e importação de DAT.
- **T5 — Documentação.** D24, README (tabela da tela), CLAUDE.md.

### ⚙️ Configuração no banco, editada no painel — ordem de serviço EVS-WO-006

Decisão do dono; registro em [`docs/DECISIONS.md`](docs/DECISIONS.md) (D23, substitui a D5). Uma linha por tarefa:

- **T0 — Banco de configurações.** `~/.config/emupipeline/settings.db`; cada gravação é uma versão (quando, quem: painel, terminal, importação).
- **T1 — Carregamento pelo banco.** Validação única, recusa campo a campo; o `config.yaml` antigo é importado uma vez e depois ignorado com aviso.
- **T2 — Terminal.** `emupipeline config show|get|set|unset|history|restore|import|export`.
- **T3 — API do painel.** Ler, gravar (422 campo a campo, 409 em conflito), histórico, restaurar, seletor de pasta.
- **T4 — Tela Configurações.** Gerada do schema: faixa, escolhas, padrão e explicação de cada campo; seletor de pasta; histórico com "o que muda"; abre sozinha quando nada está configurado.
- **T5 — Testes.** Cada teste tem o seu banco; o guarda de isolamento confere também um banco "real"; `core/settings.py` no teste de mutação.
- **T6 — Documentação.** D23, README, CLAUDE.md.

### ⚠️ Mudanças incompatíveis (WO-006)

- O `config.yaml` não é mais lido a cada execução: é importado uma vez (o arquivo não muda). Depois, mude pelo painel ou por `emupipeline config set`.
- `--config` saiu de `emupipeline` e de `emupipeline trash`. Outro banco: `EMUPIPELINE_SETTINGS=<arquivo>`.
- `config.yaml.example` saiu: a explicação de cada campo está na tela (e em `emupipeline config show`).
- Mensagens de recusa da configuração em português; o campo é escrito com pontos (`videos.crf`).

### 🗂️ Uma pasta por mídia — ordem de serviço EVS-WO-005

Decisões do dono; registro em [`docs/DECISIONS.md`](docs/DECISIONS.md) (D22). Uma linha por tarefa:

- **T0 — Leitura configurável.** `scan.recursive` (padrão `true`) e `scan.max_depth` (padrão sem limite; `0` = só a pasta) valem para todo step.
- **T1 — Schema 5.** `paths.images`, `paths.images_inbox` e `paths.videos`; o config antigo é migrado sozinho, com uma nota por chave.
- **T2 — Não processa duas vezes.** O `state.db` registra o que cada step produziu (conteúdo + configurações); a próxima execução pula. Mudou o arquivo ou a configuração: roda de novo.
- **T3 — No lugar.** Converter, ampliar, presets, normalizar e otimizar vídeos gravam na mesma pasta; o anterior vai para `.emupipeline-original/`. Organizar lê a caixa de entrada.
- **T4 — Step 14 removido**, com a confirmação `DELETAR` do painel: o converter guarda o PNG sozinho.
- **T5 — Documentação.** README (pastas, steps, configuração), D22, CLAUDE.md, exemplo do config.

### ⚠️ Mudanças incompatíveis (WO-005)

- `paths.input_imgs`, `output_imgs`, `videos_dir`, `upscale_input`, `upscale_output` viram `paths.images`, `images_inbox`, `videos` (migração automática).
- Saem `imaging.apply.{folder, output_dir, replace_source}`, `imaging.normalize.{folder, output_dir}`, `imaging.triage.folder`, `webp.delete_original`, `videos.delete_original`.
- Imagens e vídeos passam a ser alterados no lugar (os anteriores ficam restauráveis).
- O step 14 (limpar originais) não existe mais; `emupipeline trash purge` libera o espaço.

### 📁 Originais ao lado do arquivo — ordem de serviço EVS-WO-004

Decisões do dono; registro em [`docs/DECISIONS.md`](docs/DECISIONS.md) (D21). Uma linha por tarefa:

- **T0 — Um varredor de pastas.** `core.paths.walk_files` substitui 11 varreduras soltas; pula toda pasta oculta abaixo da raiz. Corrige: pasta dentro de uma oculta (`~/.var/app/…`, Flatpak) era varrida como vazia; Compress, gamelist, Validate, Compare, KPI e Clean entravam em pastas ocultas.
- **T1 — Pasta de originais.** Arquivo descartado ou substituído vai para `.emupipeline-original/<execução>/` **na pasta do próprio arquivo** (mesmo disco, só um rename), com `noload.txt` para o ES-DE não mostrar a pasta. `emupipeline trash list|restore|purge` continua igual e ainda acha as execuções antigas; o `purge` remove a pasta quando ela fica vazia.
- **T2 — Textos.** Resumo, painel e CLI dizem "pasta de originais".
- **T3 — Rota do upscale ligada por padrão** (`upscale.route: true`): pula vazias e grandes, amplia pixel art por vizinho mais próximo.
- **T4 — Documentação.** README 8.1, D21, CLAUDE.md, exemplo do config.

### ⚠️ Mudanças incompatíveis (WO-004)

- Arquivos descartados não vão mais para `base_dir/.emupipeline-trash` nem `~/.local/share/emupipeline/trash`; vão para `.emupipeline-original/` ao lado de cada arquivo. As execuções antigas continuam restauráveis.
- `upscale.route` passa a ser `true` quando o config não diz nada.
- Nenhum step lê pasta oculta (nome começando com `.`) dentro das pastas configuradas.

### 🧰 Um especialista por função — ordem de serviço EVS-WO-003

Princípios D13 (uma ferramenta por função, sem reserva), D14 (uma implementação por função) e D15 (todo teste nasce vermelho), em [`docs/DECISIONS.md`](docs/DECISIONS.md). Uma linha por tarefa:

- **T0 — Regras escritas e cobradas.** `tests/conventions/test_single_source.py`: hash, programa externo, `which`, tamanho legível e `magick` num lugar só; sem `import` opcional com reserva; só `xdg-open`.
- **T1 — Módulos únicos.** `core/hashing.py` e `core/exec.py` substituem 5 cópias de hash e 7 chamadas soltas de `subprocess`.
- **T2 — pydantic obrigatório.** Sai a validação de reserva.
- **T3 — Caminho de programa só em `tools.<id>.path`** (schema 2, migração automática; a chave antiga é recusada com o nome da nova).
- **T4 — ImageMagick, o único motor de imagem.** AppImage 7.1.2-35 fixado com SHA-256; política própria (só os formatos usados, sem URL/script) e limites (`imaging.limits`). `decode_check` reprova também aviso: um JPEG truncado só gera aviso e sai com código 0.
- **T5 — Pillow removido** do produto, dos testes e do lock.
- **T6 — Um upscaler: `upscayl-bin`** com os modelos do Real-ESRGAN fixados; `upscale.model` e `upscale.models_dir` (modelos NCNN próprios). Saem waifu2x e o binário original do Real-ESRGAN. O binário devolve 0 mesmo com modelo errado: o step confere o modelo antes e decodifica a saída depois.
- **T7 — `emupipeline upscale-bench`:** tempo e erro (RMSE) de cada modelo e tile na sua GPU.
- **T8 — Triagem de imagens (step 15, só relata):** pequenas, vazias, borradas, pixel art e duplicatas; CSV e HTML; medidas em cache no `state.db`.
- **T9 — Presets de imagem (step 13):** operações fechadas e validadas, presets embutidos e próprios (`imaging.presets`); saída em outra pasta por padrão.
- **T10 — Rota do upscale pela triagem** (`upscale.route`): pula vazia e grande, amplia pixel art por vizinho mais próximo; nitidez pós-upscale vira preset (`upscale.post_preset`, schema 4).
- **T11 — Prévia antes/depois** de um preset no painel.
- **T12 — Normalizar para o ES-DE (step 16)** em tamanho de Deck ou TV; presets de restauração **refeitos por medição** — os antigos pioravam todas as imagens de teste (D20).
- **T13 — Estudo do ES-DE (D16):** sem AVIF (o ES-DE não lê), sem step de miximage (o ES-DE já gera), pasta oculta não some no ES-DE padrão.
- **T14 — Título aproximado medido (D17):** fica o `difflib`; o `rapidfuzz` era 11× mais rápido, mas errava 9 casos que o `difflib` acertava.
- **T15 — Teste de mutação** (`mutmut`) em oito módulos de segurança, meta de zero sobreviventes (job semanal). Na primeira rodada sobreviviam 370 de 1.231 mutantes, em módulos com 100% de cobertura.
- **T16 — Documentação:** `CLAUDE.md`, `docs/DECISIONS.md` (D7–D20), README (seções 7.14–7.16, modelos NCNN), `config.yaml.example` com a seção `imaging`.

### 🐞 Defeitos achados pelos testes desta ordem

- `verify`: stderr e stdout de chdman/dolphin-tool eram colados sem separador na mensagem; nível de verificação desconhecido virava `basic` em silêncio.
- Config: caminho vazio (`""`) virava a pasta atual (ou o `base_dir`, em `paths`); agora é recusado ao carregar.
- dHash: erro sem stderr dizia só `dHash: `.
- Converter para WebP pintava o fundo transparente de branco (logos ganhavam um retângulo branco); agora a transparência é mantida.

### ⚠️ Mudanças incompatíveis (WO-003)

- Em `upscale`, saíram `engine`, `workers`, `noise`, `recursive`, `post_process` e `unsharp`. A migração (schemas 3 e 4) converte: `engine` → `model`, `workers` → `threads`, `unsharp` → um preset em `imaging.presets` usado por `post_preset`. Chave antiga num config já migrado é recusada com o nome da nova.
- `tools.waifu2x` e `tools.realesrgan` são removidos pela migração.
- `paths.bin_*` e `compress.*_bin` foram para `tools.<id>.path`.
- Pillow e waifu2x não são mais usados nem instalados.
- Caminho vazio no config é erro (antes virava a pasta atual).

### 🛡️ Segurança dos arquivos do usuário — ordem de serviço EVS-WO-001

Decisões em [`docs/DECISIONS.md`](docs/DECISIONS.md). Uma linha por tarefa:

- **T0 — CI em todo push.** O CI roda em qualquer branch e em PRs, instala só pelo `uv.lock` e testa Python 3.11–3.14.
- **T1 — Guarda de caminhos.** O config recusa `/` e a home inteira como pasta; pasta que um step apaga ou recria (ex.: `compare.output_dir`) tem de ficar dentro do `base_dir`. O Compare troca a pasta de saída inteira de forma atômica.
- **T2 — Lixeira por volume.** Arquivo apagado ou substituído por um step vai para uma lixeira **no mesmo disco** (`safety.delete_mode: trash`, padrão). Novos comandos `emupipeline trash list | restore | purge`. Todo resumo de execução diz quanto foi para a lixeira e que o espaço só é liberado ao esvaziá-la.
- **T3a — Verificar antes de descartar.** O Clean decodifica o WebP antes de apagar o PNG (antes só olhava o tamanho).
- **T3b/T3c — Escrita em duas fases.** Compress e Optimize gravam em `.partial`, conferem a saída (`chdman verify`, `dolphin-tool verify`, cabeçalho CSO/ZSO, `ffprobe` com duração) e só então renomeiam e descartam o original. Novo `compress.verify_level` (`basic`/`full`) e opção `--reverify`.
- **T4 — Organize em três fases.** Planeja, decide (exato vence aproximado; maior nota vence) e coloca. Registro `.emupipeline-placements.json`; nova opção `images.fuzzy_action` (`place`/`report_only`). O relatório de auditoria mostra tipo de match e nota, com HTML escapado.
- **T5 — Clean sem confirmação não apaga.** `process_file` chamado direto (sem `confirmed`) não apaga nada.
- **T6 — Testes isolados da máquina.** A suíte usa HOME, XDG e config falsos, bloqueia a rede e prova isso num teste próprio. O programa não procura mais `config.yaml` na raiz do repositório.
- **T7 — Regras viram testes.** `tests/conventions/test_rules.py` checa por AST as regras do `CLAUDE.md` (sem `print`, descarte só pela lixeira, programas só por `locate`, guarda de modo antes de I/O, 3 modos testados, sem `pickle`, supressões com motivo…).
- **T8 — Disjuntor.** Um lote em que tudo falha para sozinho (`safety.breaker`: 10 erros seguidos ou 20% dos tentados com pelo menos 3 erros; ajuste por step).
- **T9 — Ferramentas com versão fixa.** `tools install` instala a versão testada e confere o SHA-256 fixado no manifesto. `--latest` para a mais nova; sem checksum, só com `--allow-unverified` (terminal). Lock em `tools.lock.json`.
- **T10 — Cache de DAT em SQLite.** `.cache/dat-cache.db` substitui o pickle ao lado do DAT; chave é o SHA-256 do conteúdo. A identidade do DAT entra no `metrics.json` e no relatório de auditoria.
- **T11 — CI reprodutível e binário testado.** Versões fixas de uv, Node, igir, twine e PyInstaller; o binário passa por um teste de fumaça com todos os steps; `pip-audit` semanal. Ruff ganha regras de segurança (S), exceções genéricas (BLE) e complexidade.
- **T12 — Versão num lugar só.** `__version__` vem dos metadados do pacote (`pyproject.toml`).
- **T13a — Contexto de execução.** Cada execução tem um `run_id` e congela o config com que começou.
- **T13b — Fim do singleton de config.** `load_config()` devolve um `AppConfig` imutável; `get_config()` carrega só quando chamado. Steps leem o config da execução, mesmo se o painel recarregar no meio. `config.yaml` ganha `schema_version`. `emupipeline.core.config.cfg` continua por uma versão, com aviso.
- **T14 — Cobertura.** `cli.py` passa a ser medido; lixeira, verificação, caminhos e contexto exigem 100% de linhas e ramos.
- **T15 — Painel endurecido.** Pedidos que mudam algo vindos de outra origem recebem 403; CSP estrita, sem estilos ou scripts inline; fontes locais; documentação Swagger desligada.
- **T16 — Documentação.** `CLAUDE.md` com cada regra e seu teste; `docs/DECISIONS.md`; README com lixeira, restauração e novas opções.

### ⚠️ Mudanças incompatíveis

- Python mínimo passa a ser **3.11** (o 3.10 chegou ao fim da vida).
- `ConfigLoader` foi removido. Use `get_config()` / `load_config()`.
- O cache de DAT em pickle não é mais lido (é refeito uma vez, em SQLite).
- `tools install` sem versão fixa (ffmpeg, ImageMagick, igir) pede `--latest` e, sem checksum, `--allow-unverified`.

### 🐛 Corrigido nesta ordem de serviço

- O binário do release não tinha nenhum step (faltava `--collect-submodules`).
- O WebPConverter quebrava em `ProcessPoolExecutor` (`cannot pickle '_thread.lock'`).
- `maxcso --zst` não existe: ZSO usa `--format=zso` e extensão `.zso`.
- Organize: com várias threads, um match aproximado podia sobrescrever um exato.
- O log de arquivo continuava apontando para a pasta antiga depois de recarregar o config.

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

## [5.0.0 em desenvolvimento] — 2026-02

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
