# Target list

This folder holds the list from which the user picks a target, together with its search box and its Filter Targets panel. The displays share it, so a target is found the same way on each of them.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How the filters work

1. **Catalog or camera.** The user picks a catalog, a camera or both. A target must match both choices. A target without a stack appears only under No Image.
2. **Order.** The list is sorted by name or by the most recent frame.
3. **Search.** The search box narrows the list by name.

The catalog, camera and order are shared by the displays and saved on the computer. A selected target stays selected when the filters hide it. If the camera data cannot be read, the list still works without it.

## Files

| File | What it does |
| --- | --- |
| `RadioListManager.tsx` | Lays out the column: the filter panel, the search box, the list and the action buttons. The column can fold to a strip |
| `RadioListFiltering.tsx` | The search box |
| `TargetListFilterPanel.tsx` | The Filter Targets panel |

The rules for matching and sorting are in `ui/common/hooks/targetListFiltering.ts`. The saved choices are in `ui/common/state/targetListFilterStore.ts`.

## Links

- [Target list in the user guide](../../../documentation/user_interface/manual/window.md#target-list)
- [Shared components](../components/README.md)
