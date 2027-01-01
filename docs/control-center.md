# Control Center

[← All guides](../README.md#guides)

The Control Center is a page that runs on your computer. To start it:

```bash
emupipeline --web
```

Your browser opens at `http://127.0.0.1:8765/`. To stop the server, press `Ctrl+C` in the terminal.

| Option | Meaning |
|---|---|
| `--port N` | Use a different port. |
| `--no-browser` | Do not open the browser. |
| `--host ADDRESS` | Listen on a different address. The default is this computer only. |

> **Warning:** With a network address in `--host`, a person who has the address and its token can start runs and delete files. Use it only on a network that you trust. Open the full address that the terminal shows (`http://…/?token=…`). The token is new at each start.

The menu at the top has five areas. **Tema claro** changes the colors. You can use the full page with the keyboard only.

## Executar: run the steps

![The Executar area after a run](images/control-center.webp)

1. **Select the steps.** Click **Marcar os prontos** for the automatic steps that can run now, or select each step. The tags show if a step changes files (`muda arquivos`) and if something is missing (`falta: …`).
2. **Check the order.** Drag a step, or use **↑** and **↓**. To remove a step, use **✕**.
3. **Set the options.** You can set how many files run at the same time, and what to do if a step fails.
   **Conferir de novo os CHD/RVZ/CSO** (`--reverify`, only for Compress ROMs) checks the files that exist already, and makes again each file that fails.
4. **Select the mode.** **Simular** and **Auditar** change nothing. **Executar** changes your files. See [the three modes](steps.md#the-three-modes).
5. **Start the run.** Before a real run, a window shows the steps that can replace files.

If a program is missing, the Control Center offers to install it first.

### The order of the steps

The page warns you when an order gives a worse result, and tells you why. **Ordem recomendada** puts the steps back in the best order.

![A warning: enlarge the pictures before you convert them to WebP](images/sequence.webp)

### Favorites

A favorite keeps the steps, their order, the mode, and the options.

- To save a favorite, click **★ Salvar…** and type a name.
- To use a favorite, select it in the list.
- To run it in the terminal: `emupipeline --favorite "NAME"`.

### Progress and log

While a step runs, you see the files done, the time left, and the files in work. When it ends, you see the counts, the space saved, and a link to the report.

- **Cancelar** stops the run. The files in work finish first.
- **↩ Desfazer** puts back each file that the run replaced.
- States: `○` waiting, `►` running, `✓` done, `✗` error, `–` skipped, `■` cancelled.

## Imagens: pictures

![A faded cover, before and after a preset](images/images.webp)

| Card | Use |
|---|---|
| **Testar um ajuste de imagem** | Select a picture and a preset, then click **Ver antes e depois**. The picture does not change. |
| **Triagem de imagens** | See the pictures with a problem that the [image triage](steps-images.md#image-triage) found. |
| **Comparar modelos de ampliação** | Measure each model on your GPU. See [the benchmark](steps-images.md#compare-the-models). |

## Catálogo e DATs

![The catalog, with the files of each system](images/catalog.webp)

- **Importar DAT…** and **Varrer uma pasta…** fill the catalog. See [Catalog and DATs](catalog.md).
- **Baixar…** downloads DATs. **Empacotar…** makes a backup pack.

## Resultados: results

- **Originais guardados** has the files that the steps replaced. See [Recover files](recover-files.md).
- **Relatórios** has the reports. A green dot shows a file of the last run.

## Ferramentas e pastas: tools and folders

- **Ferramentas** shows each program and its version. See [Install](install.md#install-the-external-programs).
- **Pastas** shows each folder. Green: it exists. Red: it does not exist. Yellow: the program will make it.
- **Recarregar** reads the settings again, if you changed them in the terminal.

## Configurações: settings

![The Settings window, with the WebP group](images/settings.webp)

Each field shows its meaning, its range, and its default. The folder button selects a folder, and the page button selects a file. If a value is not correct, the error is next to the field and nothing is saved.

**Histórico** shows all the versions. You can see what changed and put back a version.

## Good to know

- Only one run can be active at a time. Close the page if you want: the run continues.
- A catalog, download, or installation command that writes nothing for a long time stops. The limit is 60 minutes (installation: 20 minutes). The log tells you.
- An installation with the administrator password cannot be cancelled from the page.
- The server has a JSON API. Its description is at `http://127.0.0.1:8765/api/openapi.json`.
