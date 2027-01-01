# Shared components

This folder holds the parts that every screen is built from: buttons, text fields, lists, panels and dialogs. Sharing them gives the app one look and one set of keyboard and screen-reader rules. A screen uses these parts and does not restyle them.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This document also defines each term the first time it appears.

The look of the whole app, such as colors, words and dates, is in the [style guide](../../STYLE_GUIDE.md).

## Rules

- **Use the shared control.** Outside this folder, do not write a raw button, input, select or text area.
- **Change the look here.** To make a control look different, add an option to the component. A screen's own stylesheet may place a control, but not color or resize it.
- **Use the theme.** Colors, font sizes, spacing and corner sizes come from `ui/common/styles/theme.css`.
- **No tooltips.** The app shows no hover text on its controls, unless the user asks for a specific one. Give a button that has only an icon an `aria-label`, which screen readers read.
- **Show a status with a word.** Color alone is not enough.
- **Load every panel the same way.** Show a gray placeholder only when there is no data yet. Keep data on screen while it is read again. Loading and empty are different states.

ESLint and Stylelint, the tools that check the code, enforce most of these rules.

## A button that waits

A button that was clicked turns white until what it asked for is done. `Button` does this itself, so a screen keeps no busy flag of its own.

- **Give the command back.** `onClick` returns the command's promise, and the button is white until it ends. A result of `false`, or a failure, ends it at once; whoever made the call reports the failure.
- **On and off.** A button with `pressed` stays white until `pressed` turns true, for at most 15 seconds. The button that is on now stays blue until then. A click that starts nothing returns `false`.
- **One click.** A white button takes no second click, except a stop button (`repeatable`).
- **No flash.** Work shorter than a tenth of a second shows nothing.
- **`pending`** draws the same look for what a click does not explain, such as a form sent with the Enter key.

## Controls

| Need | Component |
| --- | --- |
| An action | `Button`, or `SplitButton` when related actions sit behind an arrow |
| One choice from a list | `PopoverSelect` (with `searchable` for a long list), or `SessionPicker` for a past night or the live view |
| Text or a number | `TextInput`, `NumberInput` |
| Yes or no | `Checkbox` |
| A value in a range | `Slider` |
| A file | `FileInput`, opened from a `Button` |
| Two or more views | `Tabs`, or `TabView` with its panels |
| A long list to pick from | `SelectableList` |
| A small label or a status | `Badge`, `StatusChip` |
| An explanation | `InfoButton` |
| A link to a web page | `ExternalLink` |

## Other parts

| Files | What they are for |
| --- | --- |
| `GenericDisplayLayout`, `SectionPanel`, `CollapsibleColumn`, `ControlLayoutComponents` | The columns and panels of a display |
| `Card`, `FormRow`, `Toolbar`, `ListActions`, `Popover`, `useAnchoredMenu` | Smaller layout parts and menus |
| `DetailList` | Labels with values, each label at the left of its value |
| `WarningList` | The names of what is wrong with a result |
| `Skeleton`, `EmptyState`, `ProgressBar`, `BusyStatus`, `ErrorBoundary`, `PanelErrorBoundary` | The loading, empty, progress and failed states |
| `BaseModal`, `ConfirmDialog`, `AddTargetModal`, `FitsHeaderModal`, `IngestFramesModal` | Dialogs |
| `ToastProvider`, `CurrentTargetAnnouncer` | Short messages on screen and for screen readers |
| `StarFilterBar`, `StarBadges`, `PlanningTimeIndicator`, `SwitchDisplayButton` | Parts for stars, the planning time and moving between displays |
| `plotting/` | The shared charts |
| `quality/` | The loading, empty and error states of the quality panels |
| `tests/` | The tests |

## Links

- [Window and views in the user guide](../../../documentation/user_interface/manual/window.md)
- [Target list](../radioList/README.md)
- [Shared utilities](../utils/README.md)
