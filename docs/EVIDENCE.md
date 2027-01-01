# Evidência por step

Cada step é provado com o programa real, um por vez. Um verificador à parte, que não usa
código do projeto, confere o resultado. Fica aqui o que foi medido e o que não foi.

> Os números dos steps neste registro são os de antes da 5.1 (D39): 1 `dat_split`, 2 `rom_manager`, 3 `validate_roms`, 4 `compare_folders`, 5 `organize_images`, 6 `convert_webp`, 7 `upscale_images`, 8 `optimize_videos`, 9 `generate_metadata`, 11 `ports_launchers`, 12 `compress_roms`, 13 `image_presets`, 15 `image_triage`, 16 `image_normalize`.

## Step 1: dividir o DAT (2026-12-31)

DAT real do FBNeo (9.355 jogos, 15,5 MB) e um do tamanho do MAME (46.775 máquinas, 193 MB),
montado a partir dele porque a rede do teste não deixou baixar o do MAME.

| O que foi provado | Resultado |
|---|---|
| Nenhum jogo perdido, repetido ou alterado; cabeçalho igual | 9.355 de 9.355, em 22 DATs |
| O igir 5.8.1 lê os 22 DATs e o DAT mestre | os mesmos 9.355 jogos |
| Lista `hack, mahjong, quiz` | 790 fora, todos listados; *Shackled* fica |
| Simular × executar (dividido ou um só, com ou sem BIOS) | o mesmo número de DATs |
| Página HTML, zip, texto antigo, vazio, cortado, pasta, sem jogos | erro que diz o que fazer; os DATs anteriores ficam |
| 24 mortes (`kill -9`) no meio, 3 delas durante a troca | nenhum DAT cortado; rodar de novo recupera; sem sobras |
| Desfazer, com o comando mostrado no fim da execução | os DATs voltam byte a byte (antes, 0 restaurados) |
| Tempo e memória, FBNeo | 1,4 s, 50 MB |
| Tempo e memória, tamanho do MAME | 13,8 s, 55 MB (antes 15,1 s, 2.045 MB) |
| Painel: simular, confirmar, executar | concluído; a confirmação fala do que este step faz |

Não provado: o DAT original do MAME.

## Step 2: organizar ROMs (2027-01-01)

Três acervos com ROMs geradas para o teste, e o igir 5.8.1 e o chdman de verdade: um de 27
casos difíceis, um de 2.500 jogos (962 MB) e um com a estrutura inteira do FBNeo (9.355 jogos,
33 BIOS; nomes, clones e BIOS do DAT real, conteúdo inventado e pequeno). O verificador abre
cada zip da saída, confere o CRC do conteúdo e compara com o DAT.

| O que foi provado | Resultado |
|---|---|
| FBNeo inteiro, um por família | 2.958 zips, 0 problemas |
| FBNeo inteiro, todos os clones | 9.320 zips, 0 problemas; os 35 restantes estão no log, com o motivo |
| Zip estragado, cortado ou vazio na entrada | não vai; se há outro clone bom, ele vai |
| ROM antiga, lixo ou zip estragado já na saída | trocada pela certa; a anterior fica nos originais |
| Renomeada, em subpasta, repetida, em pedaços, sem BIOS, sem CHD, `nodump` | copiada certa, ou fora com o motivo certo |
| Jogo com CHD (chdman) | zip e CHD copiados |
| 12 mortes (`kill -9`) no meio da cópia | 0 zips cortados; rodar de novo completa e limpa as sobras |
| Simular × executar | os mesmos números; simular não grava nada |
| Pasta de entrada | nenhum byte mudou |
| Tempo | 2.500 jogos (962 MB): 10 a 12 s; FBNeo inteiro: 2 min, com outra carga na máquina |

Não provado: ROMs comerciais de verdade; o emulador abrindo os jogos; `.7z` (só testado com
o 7-Zip simulado); o modo `split` só foi conferido pelo próprio programa.

## Step 3: conferir ROMs (2027-01-01)

Os mesmos acervos do step 2. Um verificador à parte refaz a conta a partir dos zips e do DAT.

| O que foi provado | Resultado |
|---|---|
| FBNeo inteiro (9.355 zips) | 9.320 bons, igual ao verificador e igual ao igir |
| 2.500 jogos (962 MB) | 2.516 bons de 2.525, igual ao verificador |
| 25 casos difíceis | 16 bons, igual ao verificador; os outros 9 com o motivo certo |
| Estragada, cortada, vazia, incompleta, de outra versão | não contam mais como encontradas (antes, contavam) |
| Com outro nome, repetida, em pedaços, sem BIOS, sem CHD | cada uma com o motivo |
| Nome em latin-1 | lido; no step 2, que depende do igir, é avisado |
| Simular × auditar × executar | os mesmos números; simular não grava nada |
| Tempo, FBNeo inteiro | 15,5 s na primeira vez, 2,3 s nas seguintes |
| DAT do tamanho do MAME | 10 s, 859 MB de memória |

Não provado: o conteúdo de `.7z` e de `.chd` não é comparado com o DAT; o tempo da primeira
leitura de uma coleção real (dezenas de GB) depende do disco.

## Step 4: comparar duas pastas (2027-01-01)

Um verificador à parte refaz a conta com MD5, sem usar código do projeto.

| O que foi provado | Resultado |
|---|---|
| 24 arquivos difíceis, 13 em A e 11 em B (acentos em duas formas, maiúsculas, repetidos, movidos, vazios, links, latin-1) | 0 linhas erradas em 14 |
| 4.000 pares, 1.000 deles com outro nome (800 MB) | 0 linhas erradas em 4.014; 2 s, 48 MB de memória |
| Um arquivo de 700 MB de cada lado | 1,4 s, 41 MB (com os arquivos já na memória do sistema) |
| Mesma pasta, uma dentro da outra, arquivo no lugar da pasta | para com erro e diz qual |
| As duas pastas depois de tudo | MD5 de cada arquivo igual ao de antes |

Não provado: o tempo num disco lento ou na rede, que depende da leitura dos arquivos de
tamanho igual.

## Step 5: organizar imagens (2027-01-01)

Artes do box3d (223 imagens distintas) com os nomes que o libretro, o LaunchBox e o Skraper
dão às imagens. DAT do FBNeo inteiro (9.355 jogos). Um verificador à parte, sem código do
projeto, diz de qual jogo é cada imagem colocada.

| O que foi provado | Antes | Agora |
|---|---|---|
| 4.964 nomes do libretro que têm jogo no DAT | 2.046 na versão exata, 58 no jogo errado | 4.964 na versão exata |
| 2.984 nomes do LaunchBox (`Título-01`) | nenhum casava | 2.981 certos, 2 sem jogo, 1 errado |
| 2.984 nomes do Skraper (`sf2-image`) | 12 certos | 2.984 certos |
| 6.000 capas na entrada, 2.442 famílias | — | 8.662 imagens colocadas, todas certas; 5 s, 175 MB |
| 223 capas de nomes misturados | 9 versões com a capa de outra | 1.519 colocadas, todas certas |
| Arquivo vazio, cortado e página da internet | viravam capa | ficam de fora, com o motivo |
| Segunda execução | — | nada muda |
| A caixa de entrada depois de tudo | — | MD5 de cada arquivo igual ao de antes |

Limites: o que errou foi *Moon War* × *Moonwar*. Capas de outro sistema na mesma caixa de
entrada podem casar: das 3.964 do SNES, 347 casam, quase todas por terem um jogo de arcade com o
mesmo nome. Um estrago no meio da imagem só aparece no step 6 ou na triagem.

## Step 6: converter para WebP (2027-01-01)

As 223 artes do box3d, em PNG. O Chromium (outro leitor) abriu 90 pares e comparou cada pixel.

| O que foi provado | Resultado |
|---|---|
| 223 artes | 64,4 MB → 8,5 MB (−87%), 22 s com 4 processos, nenhum erro |
| 90 pares no Chromium | tamanho e transparência iguais; diferença média de 0,73 em 255, pior 1,84 |
| 26 arquivos difíceis (16 bits, paleta, CMYK, girada, link, `%`, latin-1, maiúsculas, animação…) | 18 convertidos; os outros com o motivo |
| `kill -9` duas vezes no meio e mais uma execução | 223 de 223 originais preservados, nenhum resto |
| Desfazer | todos os arquivos voltam, MD5 igual |

Comparação com o box3d, que grava com qualidade 95 (32 artes sorteadas; erro RMSE de 0 a 1):

| | Tamanho | Erro médio | Pior erro | Maiores que o PNG |
|---|---|---|---|---|
| EVS antes (85) | 14,1% do PNG | 0,0045 | 0,0117 | 2 |
| box3d (95) | 20,2% | 0,0031 | 0,0091 | 3 |
| EVS agora (85) | 14,2% | 0,0039 | 0,0096 | 0 |

Limite: a imagem maior que o WebP aceita só aparece na execução real, não na simulação.

## Step 15: triagem de imagens (2027-01-01)

Dois conjuntos: as 223 artes do box3d, e 506 imagens com resposta conhecida (45 artes sorteadas em
versões menores, comprimidas, borradas, ampliadas, em cinza e com 256 cores; e 14 telas e cenários
de pixel art e 28 desenhos lisos dos pacotes `pyxel` e `arcade`). Telas de jogos do libretro não
foram usadas: a rede do teste não permite.

| O que foi provado | Antes | Agora |
|---|---|---|
| 223 artes: tempo / segunda vez | 144 s / 26 s | 37 s / 1,5 s |
| 223 artes: maior grupo de duplicadas | 64 artes diferentes | 2 quase iguais |
| 223 artes: falsas "pixel art" | 6 | 0 |
| Borradas de propósito (90) | não medido neste conjunto | 81 achadas; as outras 9 saem como vazias |
| Nítidas marcadas como borradas (45 originais e 270 versões) | — | 0 |
| Cópias em outro tamanho ou em WebP (90) | — | 88 achadas; as outras 2 são de uma arte quase lisa (sai como vazia) |
| Grupos que misturam artes diferentes | — | 0 |
| Pixel art (14, e ampliadas 3 vezes) | — | 25 de 28 |
| Desenhos lisos marcados como pixel art (28) | — | 4, pequenos e de linhas retas |
| 26 arquivos difíceis | — | 3 estragados com o motivo; MD5 de todos igual |
| 10 mil imagens: procurar duplicadas | — | 7 s |

Limites: uma imagem ampliada só 4 vezes é apontada como borrada em 1 de cada 3; um logo transparente
e a cópia dele em JPEG com fundo branco não são reconhecidos como duplicados.

## Step 7: ampliar imagens (2027-01-01)

Programa real (upscayl-bin 20240601 e os modelos fixados), com Vulkan por software: as imagens são as
que uma GPU faria, o tempo da rede não. Arte do box3d reduzida, ampliada 2 vezes e comparada com a
verdadeira (RMSE: menor é mais perto).

| O que foi provado | Antes | Agora |
|---|---|---|
| Capa, `realesrgan-x4plus` (só a ampliação, sem a compressão do arquivo final) | 0,090 (com nitidez) | 0,065 |
| Capa, `realesrgan-x4plus-anime` | 0,101 | 0,073 |
| Capa, `realesr-animevideov3-x4` | 0,074 | 0,057 |
| Detalhe fino comparado com a verdadeira (modelo padrão) | 137% (estourado) | 88% |
| Pasta de modelos sem "models" no caminho | todas falham | funciona |
| 1920x960 com escala 4, trabalho fora da rede | 31 s | 11 s |
| 4500x5800 com escala 4 em WebP | erro depois de ampliar | pulada em 0,03 s |
| Ctrl+C com 4 imagens | outra imagem da fila começava | sai em 0,1 s, 4 originais intactos |
| 26 arquivos difíceis | 4 erros | 3 pulados com o motivo; a de 1 pixel vai pelo método simples |

Também provado: rotação, CMYK, cinza, 16 bits, transparência e nomes com `%` ou que não são UTF-8;
originais guardados idênticos (MD5); modelo x2 com escala 3 e 4; kill no meio deixa os originais e a
próxima execução termina o trabalho; pixel art ampliada pixel a pixel.

Limites: a comparação pixel a pixel (RMSE) favorece uma ampliação comum (0,052 na mesma capa), que fica
borrada; o ganho da rede é contorno nítido, não fidelidade. Texto muito pequeno pode sair redesenhado
errado. O tempo numa GPU de verdade não foi medido: `emupipeline upscale-bench` mede na sua.

## Step 13: presets de imagem (2027-01-01)

Arte do box3d: 13 imagens preparadas (capa, logo colorido, logo branco, com fundo branco, em JPEG,
pixel art, uma cor só), as 223 artes e 26 arquivos difíceis.

| O que foi provado | Antes | Agora |
|---|---|---|
| `logo_transparente` num logo branco transparente | some: fica só um fio do contorno | igual |
| `logo_transparente` num letreiro com branco dentro | buraco no meio | só o fundo sai |
| `logo_transparente` num JPEG | fundo branco, sem aviso | PNG transparente |
| Imagem de uma cor só (`logo_transparente`, `scan_antigo`) | 1 pixel vazio | fica como estava, com o motivo |
| Pixel art em WebP sem perda, `logo_transparente`: cores | 31 viram 3.721 | 31 |
| Arquivos estragados | simulação conta como bons; execução: 3 erros | pulados com o motivo nas duas |
| 223 artes, `logo_transparente` | — | 87 s; de novo, 0,6 s; originais guardados idênticos (MD5) |

Restauração, em três artes estragadas de propósito (erro RMSE contra a imagem boa; menor é melhor):

| Estrago | Sem preset | Antes (mediana) | Agora (despeckle) |
|---|---|---|---|
| JPEG qualidade 15 | 0,045 / 0,058 / 0,045 | 0,045 / 0,057 / 0,047 | 0,042 / 0,054 / 0,043 |
| JPEG qualidade 40 | 0,029 / 0,040 / 0,032 | 0,034 / 0,044 / 0,040 (pior) | 0,028 / 0,038 / 0,031 |
| Ruído | 0,029 / 0,029 / 0,030 | 0,028 / 0,030 / 0,032 | 0,019 / 0,019 / 0,016 |

Capa amarelada (35% de tom amarelo): erro de estrutura (DSSIM) de 0,106–0,123 para 0,002–0,012; com a
receita antiga, 0,007–0,026. Numa capa boa a receita nova mexe menos (RMSE 0,002–0,046 contra 0,008–0,082).

Limites: presets de restauração são para imagem estragada, uma boa pode perder um pouco. O branco
fechado dentro das letras de um logo fica (`inside: true` tira). Num fundo escuro pode sobrar um
contorno claro de 1 pixel em volta de um logo que tinha fundo branco.

## Step 16: normalizar (2027-01-01)

Biblioteca no formato do ES-DE feita com a arte do box3d: 246 imagens (capas, caixas 3D, mídia física,
logos, telas), mais versões em JPEG, WebP, CMYK, cinza, 256 cores, GIF, BMP e 4K.

| O que foi provado | Antes | Agora |
|---|---|---|
| Regravadas | 242 | 129; 113 já estavam no tamanho |
| Erro (RMSE) num WebP que já cabia | 0,0085 a cada regravação | 0 (mesmo arquivo) |
| Erro num JPEG de qualidade 70 que já cabia | 0,0022 | 0 (mesmo arquivo) |
| Logo WebP de 18 KB que já era transparente | PNG de 116 KB | o mesmo WebP |
| Pasta de originais | 76,5 MB | 62,7 MB |

Capa de 1900x2450 reduzida: igual à redução de referência (erro 0). 2ª execução: nada a fazer. Todos os
originais guardados são idênticos aos de antes (MD5). Programa morto com `kill -9` no meio: nenhum
conteúdo perdido; a execução seguinte terminou o trabalho e removeu os restos ocultos (com mais de 1 h).
Tempo: 38 s na primeira execução (4 por vez), 0,5 s na segunda.

Limites: uma foto na pasta `marquees` é reduzida ao tamanho de logo (800x320). Fundo preto de logo não
sai. Dados do arquivo (EXIF) ficam numa imagem que não foi regravada.

## Step 8: vídeos (2027-01-01)

Trechos dos 4 vídeos do box3d, em 27 arquivos: H.264, Xvid, MPEG-2, VP8, VP9, AV1, FFV1, sem compressão; áudio
AAC, MP3, Opus, Vorbis, FLAC, PCM, ADPCM; duas faixas com legenda, girado, entrelaçado, 10 bits, 4:4:4,
taxa variável, tamanho ímpar, capa embutida, nomes difíceis; e 5 arquivos estragados. ffmpeg 6.1.1.

| O que foi provado | Antes | Agora |
|---|---|---|
| Lote com arquivos estragados | parou no 3º erro; a 2ª execução parou no mesmo lugar | 19 reencodados, 5 pulados com o motivo, 0 erro |
| Capa embutida, tamanho ímpar, áudio ADPCM | erro | funcionam |
| `smart_skip: false`, três execuções | 105 → 100 → 98 KB, recomprimindo | a 2ª não toca |
| AV1 | reencodado (perda) | fica |

Originais: todos os 27 conteúdos continuam no disco (MD5). `kill -9` no meio: vídeos intactos; os restos
ocultos saem na execução seguinte.

| 1080p, 4 núcleos, 2 por vez | Resultado |
|---|---|
| 4 trechos de 30 s em H.264 pesado (50,5 MB) | 4,8 MB (−90%), SSIM 0,994 a 0,998, 92 s |
| 4 trechos de 1 min como estão no box3d (8 MB) | o H.265 sairia 23% a 32% maior: ficam; 175 s na 1ª vez, lembrado depois |

Limites: só dá para saber que o novo não fica menor depois de reencodar. O painel mostra o andamento por
arquivo, não dentro de um vídeo longo. A cor 4:4:4 e a RGB são mantidas, e alguns players não as tocam.
Um vídeo cortado antes do fim só é descoberto na execução real (a simulação lê só o cabeçalho).

## Step 9: gamelist.xml (2027-01-01)

DAT do FBNeo (9.355 jogos) e o ES-DE real, compilado do código-fonte, lendo o arquivo gerado. As ROMs são
zips com o nome certo e sem jogo dentro: o step só usa o nome.

| O que foi provado | Antes | Agora |
|---|---|---|
| Tela do jogo no ES-DE | ano, fabricante e gênero vazios | `sf2`: 1991, Capcom, Fighter / Versus |
| BIOS (33 no FBNeo) | entravam como jogos | de fora, ditas no log |
| Simulação com gamelist ilegível | dizia que ia gerar | erro, igual à execução |
| Pasta com nome em latin-1 | o step caía, sem gamelist | só esse jogo fica de fora, com o motivo |
| Favorito marcado no ES-DE | mantido | mantido |

Com 9.322 jogos: 3,1 s e 164 MB; a 2ª execução não grava nada. `kill -9` em 21 momentos, inclusive em volta
da gravação: o arquivo é sempre o antigo inteiro ou o novo inteiro, com os 601 favoritos e textos do usuário.

Step executado com o ES-DE aberto: ele não apaga a lista nova; regrava só o jogo que você mudar, com os dados
antigos dele, e mostra o resto quando reabrir.

Limites: só lê `.zip`. Uma BIOS que uma versão anterior já gravou continua no arquivo (o ES-DE a ignora). O
ano vira 1º de janeiro, porque o DAT só tem o ano.

## Step 11: atalhos de Ports (2027-01-01)

18 pastas com programas reais compilados (Linux e Windows), cada atalho **aberto**, do jeito do ES-DE e do jeito
da especificação. ES-DE real e Wine 9.0 real.

| O que foi provado | Antes | Agora |
|---|---|---|
| Atalhos que abrem | 5 dos 12 criados abriam o jogo; o step parou numa pasta em latin-1 | 16 de 16; 2 pastas de fora, com o motivo (vazia, latin-1) |
| Pasta `` Jogo $HOME `x` `` | o ES-DE tentava executar `x` | abre o jogo |
| `.exe` no Wine, com `ESYNC=1` | escolhia o relator de falhas | abre `Zelda.exe`, com a variável |
| Ports no ES-DE depois de um jogo Windows | 220 itens | 16 |
| 2ª execução | – | nada gravado |

100 jogos com 100 mil arquivos: 0,3 s.

Limites: no Wine desta prova só há programas de 64 bits. GameMode, MangoHud e umu-run não foram abertos de
verdade. O ES-DE mostra o nome do arquivo do atalho, com `_` no lugar de `$`, aspas, crase e barra invertida.

## Step 12: comprimir ROMs (2027-01-01)

Biblioteca de 36 arquivos em 7 sistemas, com `chdman` 0.289, `dolphin-tool` 0.2512.1 e `maxcso` 1.13 reais. Os
discos foram montados para a prova (setores e cabeçalhos certos, conteúdo inventado): não são jogos comerciais.

| O que foi provado | Antes | Agora |
|---|---|---|
| A biblioteca inteira | 9 de 14 jogos; parou com 3 erros | 14 de 14; 7 ruins pulados, com o motivo |
| `.bin` sem `.cue` | o `chdman` gira até o limite de 60 min | comprimido |
| Conteúdo de cada comprimido, extraído | – | 14 de 14 iguais aos originais |
| Restaurar os originais | – | os 36 arquivos iguais (SHA-256) |
| `kill -9` em 10 momentos | – | nada perdido, nenhum CHD ruim; rodar de novo termina e limpa o parcial |
| 2ª execução | – | 0,3 s, nada refeito |

Velocidade e tamanho, com 532 MB de dados variados (programas, textos, vídeos, zeros), 4 núcleos:

| Formato | Comprimir | Tamanho | Extrair (1 núcleo) |
|---|---|---|---|
| CHD de DVD, padrão do `chdman` (antes) | 150 s | 276 MB | 10,9 s |
| CHD de DVD, zstd (agora; EmuDeck) | 40 s | 281 MB | 2,5 s |
| PSP em CSO (padrão) | 107 s | 298 MB | 4,8 s |
| PSP em CHD, zstd, bloco de 2048 | 42 s | 294 MB | 2,9 s |

Os comandos do EmuDeck na mesma biblioteca falham nos dois CUEs feitos no Windows e travam no CUE sem faixa. O
script dele apaga o original com `rm` depois do código 0, sem conferir o conteúdo; isso não foi copiado.

Limites: nenhum jogo foi aberto num emulador; o suporte a zstd foi visto no código do PCSX2 2.0.0 e do PPSSPP
1.17.1. Dentro de um jogo grande o painel não mostra a porcentagem. Um `.bin` sem `.cue` cuja primeira faixa é
áudio não é reconhecido.
