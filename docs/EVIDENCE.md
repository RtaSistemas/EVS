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
