# EVS-WO-009: shared visual identity

## Resumo (pt-BR)

Os três projetos do dono (box3d, ESTh e EmuPipeline) passam a ter a mesma identidade. No EmuPipeline mudam o ícone, o nome no topo, a letra da interface e o papel de cada cor. Nenhuma função, texto ou ordem de step muda. Aprovada pelo dono em 2027-01-01; sai na 5.1.1.

## Scope

| Item | Change |
|---|---|
| Icon | `icon.svg` in the browser tab and before the name |
| Name | EMU (cyan) + PIPELINE (magenta) in Barlow Condensed 700 |
| Fonts | Inter for the interface, Share Tech Mono for paths and log; Exo 2 removed |
| Magenta | Only in the brand |
| Cyan | Only action, selection, focus, links, and progress; titles use the text color |
| Corners | 8 px for buttons and fields, 10 px for cards |
| README | Cover picture, and a section about the two other projects |

The color values of both themes do not change. The red "Executar" button stays.

## Acceptance

- `tests/unit/test_web_server.py`: fonts and licenses, icon, brand color.
- WCAG 2.2 AA tests pass in the two themes.
