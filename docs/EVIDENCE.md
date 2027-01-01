# Evidência por step

Cada step é provado com o programa real, um por vez. Um verificador à parte, que não usa
código do projeto, confere o resultado. Fica aqui o que foi medido e o que não foi.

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
