# EVS-WO-009: shared visual identity

The three projects of the owner (box3d, ESTh, and EmuPipeline) get the same identity. In EmuPipeline, the
icon, the name at the top, the font of the interface, and the function of each color change. No function,
text, or sequence of steps changes. The owner approved it on 2027-01-01; released in 5.1.1.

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

The color values of both themes do not change. The red "Run" button stays.

## Acceptance

- `tests/unit/test_web_server.py`: fonts and licenses, icon, brand color.
- WCAG 2.2 AA tests pass in the two themes.
