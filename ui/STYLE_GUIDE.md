# Style guide for the screens

One look for every screen of the desktop app. The phone app follows the same words and colors.

## Start with what is shared

Work down this list and stop at the first step that fits.

1. **Use a shared component** from [`ui/common/components/`](common/components/README.md).
2. **Use a shared style** from `ui/common/styles/`, such as `data-table` for a table.
3. **Add an option** to the shared component when the look you need is missing.
4. **Make a new shared component** when two places could use it.

A screen's own stylesheet places things: columns, gaps, heights. It sets no colors, fonts or borders for something that a shared part covers.

Every change that can be seen on a screen needs the owner's yes first.

## Which part for what

| You want to show | Use |
| --- | --- |
| A panel with a heading | `SectionPanel` |
| Labels with values | `DetailList` |
| Rows and columns | a table with the class `data-table`, and `data-table--plain` when its rows cannot be picked |
| What is wrong with a result | `WarningList` |
| A state, such as connected or offline | `StatusChip` |
| A short tag | `Badge` |
| A label with an input | `ParameterRow` for a setting, `FormRow` for a form that checks what was typed |
| No data yet, or no data at all | `Skeleton`, `EmptyState` |
| A chart | the parts in `common/components/plotting/` |
| Something to do | `Button`, or an entry in a `SplitButton` that is already there |

## Labels and values

- The label stands at the left in gray. The value stands beside it in the normal text color.
- No colon, no bold, and no line between the rows.
- A row whose value never applies is left out. A value that is missing reads "—".
- Lists use `--compact-font-size`, tables use `--table-font-size`.

## Colors

Each color has one meaning. Use these names from `theme.css`, not another name with the same color.

| Meaning | Name |
| --- | --- |
| Text and values | none: they inherit the app's text color |
| Labels, headings of a block, and what is not used | `--text-muted` |
| Can be clicked, or is selected | `--accent-blue` |
| Good, done | `--success-green` |
| Look at this | `--warning-amber` |
| Wrong, failed, or dangerous to press | `--danger-red` |

- Text is blue only when a click on it does something.
- In a warning only the symbol is yellow. The text keeps the normal color.
- Color never stands alone. A word or a symbol says the same. The one exception is a number in a table that is worth a look: it is yellow.
- Charts and the sky map have their own colors, named `--plot-…`, `--star-…` and `--sky-…`.

## Words

- State a fact in as few words as possible: "Signal and exposure", not "Do more frames help?".
- A warning names what is wrong: "Stars stretched". It gives no limits, reasons or advice.
- A step that worked is no warning.
- Show no text that the user can do nothing with. Show no internal names, numbers of checks or program text.
- Start with a capital letter and write the rest small: "Plate scale". Write table headings the same way; the shared table shows them in capitals.
- Write RA and DEC in capitals.

## Numbers and dates

| What | How |
| --- | --- |
| Total exposure | "3 s", "1 min 20 s", "47 min", "1 h 20 min" |
| Length of one picture | "0.2 s", "300 s" |
| Part of a whole | "16 of 16" |
| Date | "Dec 30, 2026" |
| Time | "8:23 PM" |
| Temperature | "-10.0 °C" |

Use a formatter from `ui/common/utils/` (`formatTotalExposure`, `formatTotalTime`). A formatter that two screens need lives there, not in one of them.

## Actions

- A panel that shows data holds no buttons of its own, except one that belongs to the value beside it, such as "View" beside a file.
- An action goes where actions of its kind already are.
- There is one way to start a thing. No second button for it.
- No tooltips.

## Links

- [Shared components](common/components/README.md)
- [Shared utilities](common/utils/README.md)
