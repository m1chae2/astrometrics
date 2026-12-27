# Star browser

This folder holds the left column that finds a star, shared by the Planetarium and the Astronomy Manager. It lists targets, slides to the stars of the picked one, and shows the matching stars while a filter is on.

## Files

| Path | What it holds |
| --- | --- |
| `StarBrowserColumn.tsx` | The column and its two levels |
| `useDrillInColumn.ts` | Which level shows, the slide, the keyboard and the focus |
| `useTargetBrowserItems.ts`, `useSpectrumList.ts` | The target list and one target's star list |
| `useTargetListFilter.ts`, `horizonCheck.ts` | The catalog, camera and horizon filters of the target list |

## Links

- [Planetarium](../../planetariumDisplay/README.md)
- [Astronomy Manager](../../astronomyManager/README.md)
