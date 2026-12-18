# Shared components

This folder holds the React components that more than one display uses. A component here must not import from any other top-level `ui/` folder. ESLint enforces that rule. The user manual explains how each display uses them.

Terms are defined in the [glossary](../../../documentation/Glossary.md). This file also explains each term when it first appears.

## Building blocks

Small components give the displays one look and one set of keyboard and screen-reader rules. Each one has tests in `tests/`.

- `Card.tsx` is a bordered box with an optional title bar. A `selected` card has a blue outline. A `current` card sets `aria-current` and a thick left edge. A card with an `onClick` can be focused and works with Enter and Space.
- `Tabs.tsx` is a tab strip that follows the WAI-ARIA tab pattern (arrow keys, Home, End and `aria-selected`). WAI-ARIA is the web standard that makes controls readable by screen readers. A tab can show a count. `TabPanel` in the same file is the matching panel. Tabs have one look: muted text with a 3px blue underline under the selected tab. Pass `size="compact"` for a tight panel (narrower side padding). `TabView.tsx` draws its header with `Tabs`. Two-way switches such as "By catalog / By camera" also use `Tabs` (the sort order of the target list too), so there is no second tab look.
- `InfoButton.tsx` is a small "i" button. Its text shows on hover, on keyboard focus and on click, so keyboard and touch users can read it. Escape or moving focus away hides it.
- `StarFilterBar.tsx` is the row of star filter chips (toggle `Badge`s) shared by the Planetarium and the Astronomy Manager; its children sit at the right end, and `singleRow` keeps it on one line.
- `StatusChip.tsx` is a `Badge` with an icon and a word, so a status is never told by color alone. Its statuses are ok, warning, error, info and neutral, and each has its own icon shape. With `details` the chip is focusable and shows that content in a popover on hover and on keyboard focus (Escape hides it).
- The app shows no tooltips. `Button`, `Badge`, `StatusChip`, `TextInput`, `NumberInput`, `Checkbox`, `Slider` and `FileInput` take no `title`, `SelectableList` rows and `PopoverSelect` options take no `tooltip` or `title`, and ESLint rejects a `title` attribute on a plain element and any `tooltip` prop. Name an icon-only control with `aria-label`. A tooltip is added only when the user asks for that one.
- `ProgressBar.tsx` is a bar with `role="progressbar"` and visible text such as "12 of 20 frames". The text is also the bar's `aria-valuetext`.
- `FormRow.tsx` is a label, an input slot, an optional unit and an inline error. The label points to the input with `htmlFor`. An error shows as an alert under the input.

## Controls

Every button, text field, checkbox and badge in the app comes from one of these components. Do not write a raw `<button>`, `<input>` or `<select>` in any folder outside `ui/common/components/`. Each component owns one stylesheet next to it. A layout `className` (margin, position, flex) is fine; colors and sizes are not.

| Need | Use |
| --- | --- |
| An action | `Button.tsx`. `variant` is `primary`, `secondary`, `danger` or `ghost` (no fill). Leave it out for the plain blue button. `size` is `small` (24px tall) or `square` (a 36px icon button). `pressed` makes a toggle (it sets `aria-pressed`). `active` only draws the active look. `control` is for hardware command buttons. A button is `type="button"` unless you pass `type="submit"`. |
| An icon, a close mark or a row that is a button | `Button` with `variant="ghost"`. Its rules have no weight, so the row's own class decides the look. |
| A small status or tag | `Badge.tsx` with a `tone`: ok, warning, error, info, neutral, accent or purple. With `onClick` it is a button; add `pressed` to make it a toggle (`aria-pressed`). `StatusChip` adds an icon and a word. |
| One choice from a list | `PopoverSelect.tsx` (no native select anywhere). |
| A main action with a few related actions behind an arrow | `SplitButton.tsx`. The left part is a `Button` (same `variant` and `size`); the arrow opens a menu of `options` and reports the picked id. `fill` spans the container (the main part grows, the arrow keeps its width). The menu is drawn in a portal under the control, or above it near the bottom of the window, using `useAnchoredMenu.ts`, which `PopoverSelect` shares. `busy` turns both parts off. A disabled option is dimmed and picks nothing. |
| Text, password or search | `TextInput.tsx` (`width="short"` or `"fill"`, `centered`, `size="small"` for a panel header or toolbar, `appearance="inline"` for a field with no edge or fill that is part of a line of text, such as the Command Console's entry line). |
| A number | `NumberInput.tsx`. It takes the same props, plus `min`, `max` and `step`. |
| A yes or no | `Checkbox.tsx`. Pass `label`, or `aria-label` for a box with no text. |
| A range | `Slider.tsx`. |
| A file picker | `FileInput.tsx`. Hide it and open it from a `Button`. |
| Two or more views | `Tabs.tsx`. |

The `btn` class family lives in `Button.css`: 36px tall, 14px text and 6px corners; the small size is 24px tall with 11px text. Text fields use `.entry` (`TextInput.css`): 38px tall with 6px corners; `size="small"` makes it 24px tall with 11px text (`.entry--small`), the same height as a small button and a compact `PopoverSelect`. `appearance="inline"` (`.entry--inline`) drops the edge, fill and padding and takes the font and color of the line around it. Badge rules live in `Badge.css`. Checkboxes, radio buttons and sliders take the theme accent color.

### Lint rules

- ESLint (`eslint.config.js`) fails a raw `<button>`, `<input>`, `<select>` or `<textarea>` in any `.tsx` file outside this folder and the tests. It also fails a `className` that holds the word `btn` or a `btn--` modifier (use `<Button variant size>`), and an inline `style` color (`color`, `background`, `backgroundColor`, `borderColor`, `fill` or `stroke`) that starts with `#`, `rgb` or `hsl`. Use a CSS class with theme tokens from `ui/common/styles/theme.css` instead.
- Stylelint (`build/stylelint/selector-ownership.mjs`) gives each control's classes to one stylesheet: `.btn*` and `.btn-ghost*` to `Button.css`, `.tabs*` to `sharedComponents.css`, `.badge*` and `.status-chip*` to `Badge.css`, `.popover-select*` to `popoverSelect.css`, `.split-button*` to `splitButton.css`, `.entry*` to `TextInput.css`, `.checkbox*` to `Checkbox.css` and `.collapsible-column*` to `collapsibleColumn.css`. Any other stylesheet that names them, even in a descendant selector such as `.panel .btn`, fails, and so does a legacy one. To change a control for one screen, use a prop (`fit`, `truncate` and `fullWidth` on `Button`, `fill` on `PopoverSelect`, `width` and `appearance` on `TextInput`) or add a prop here. Give a layout `className` to the component and style that class instead.

### Allowed raw elements

These are the only raw controls. All of them are inside `ui/common/components/`, which the lint rule skips.

- The component files themselves: `Button.tsx`, `TextInput.tsx`, `Checkbox.tsx`, `Slider.tsx` and `FileInput.tsx` render the native element.
- `Tabs.tsx` (a tab is a native button with `role="tab"` and its own arrow-key handling), `PopoverSelect.tsx` (its trigger and menu entries), `SplitButton.tsx` (its menu entries) and `InfoButton.tsx` (its trigger, which owns focus and its popover): their look is a tab, a menu row or an info mark, not a regular button.
- `SelectableList.tsx` draws one radio input per row. A list can hold thousands of rows, so each row is kept as light as possible. A row can carry its own small badges (`badges`, drawn with `Badge`), `compact` draws short label and value rows (small dim label at the left, the item's `detail` muted at the right), and `wrapLabels` lets long names wrap onto two lines; every row then gets the taller height so the rows stay evenly spaced.

## Loading

Every panel on every display loads the same way, with `Skeleton.tsx`: grey placeholder shapes in the layout of the coming content, with a slow, faint pulse between two close greys (no moving highlight). Nothing jumps when the data arrives. With `prefers-reduced-motion` the pulse stops and the shapes stay a static grey. Its colors, sizes and timing are tokens in `ui/common/styles/theme.css` (`--skeleton-*`).

- `Skeleton` has a `variant`: `rows` (table rows, with `columns` and `count`), `list` (two-line items such as the target list, with `count` and `lines`), `keyValue` (label and value lines), `chart` (a plot area with an axis line), `block` (an image or canvas area: no shapes, the area stays empty and only the thin moving bar runs along its top edge) and `line` (one bar, for a table cell). The `label` prop is required. It is hidden text for screen readers, for example "Loading guiding for this night". The skeleton is a `role="status"` region with `aria-busy`.
- `PanelBody` is the one panel pattern. Pass `loading` (no data yet), `refreshing` (data is shown and is being read again) and the `skeleton` props. While `loading` the skeleton shows. While `refreshing` the content stays and an `UpdatingBar` shows. `SectionPanel` takes the same three props (`loading`, `skeleton`, `refreshing`) and draws the bar along its top edge.
- `UpdatingBar` is a thin moving bar. It is also used with `inline` under a status line for a job that is running (stacking, making a picture).
- Use a skeleton only when there is no data yet. Refreshing data that is already shown must never blank the panel. "Loaded, nothing here" is `EmptyState`; loading and empty stay distinct.
- ESLint fails "Loading..." or "Loading…" text in JSX outside this folder. Stylelint gives `.skeleton*`, `.panel-body*` and `.updating-bar*` to `Skeleton.css`.

## Other components

- `SectionPanel.tsx`, `GenericDisplayLayout.tsx` and `TabView.tsx` lay out the displays.
- `CollapsibleColumn.tsx` folds a display's left column to a thin strip with its title running down it and the selected item under it, such as "Targets" and "M 31". An optional second item, such as the star picked in the target's star list, follows the first ("Albireo · HD 338506"); a long note ends in an ellipsis, and screen readers hear all of it. Clicking the strip, or pressing Enter on it, opens the column again. While the strip shows, `collapsibleColumn.css` narrows the display's left grid column, so the rest of the screen gets the room. With `side="right"` it folds a right-edge column to a strip on that edge (the Command Console's Console panel, Image Processing's Frame Analysis, the Image Viewer's Information column); with `side="bottom"` it folds a block under a viewer to a bar (Image Processing's File Browser). Screens remember the choice for this viewer with `usePersistentFlag(key, false)` from `ui/common/hooks/usePersistentFlag.ts`. Image Processing and the Image Viewer get the left strip through `RadioListManager`; the Astronomy Manager and the Planetarium wrap their whole column in it.
- `BaseModal.tsx`, `ConfirmDialog.tsx`, `AddTargetModal.tsx`, `FitsHeaderModal.tsx` and `IngestFramesModal.tsx` are dialogs.
- `SelectableList.tsx`, `ListActions.tsx` and `Popover.tsx` are controls. `Popover.tsx` also exports `PopoverMenu`, `PopoverHeading`, `PopoverRow` and `PopoverRowValue` (`popover.css`), the same panel, 13px rows and headings as the compact `PopoverSelect` menu; put `Checkbox size="menu"` rows in it.
- `PopoverSelect.tsx` is the shared single-choice picker. It takes a label, a list of `{id, label, detail?}` and the picked id. Pass `emptyLabel` to add a first "nothing picked" choice that reports `null`. It is our own menu, so it follows the dark theme, unlike a native select. Use it instead of a native select: no screen in the app uses one now. `disabled` dims it, `size="compact"` makes a small toolbar-size button, and `placement="above"` opens the menu upward for a picker at the bottom of a panel. `SessionPicker.tsx` is `PopoverSelect` with a "Live" first choice. The Planetarium toolbar and the Observatory Manager use it.

- `EmptyState.tsx` and `ErrorBoundary.tsx` show the empty and failed states. `EmptyState variant="loading"` shows the list `Skeleton`. See "Loading" below.
- `quality/` holds `QualityPanelState.tsx` (the loading, empty and error states of the Observatory Manager panels) and `quality.css`.
- `plotting/` holds the shared chart components.

## Styling rule

Colors, font sizes, spacing and corner radii come from the tokens in `ui/common/styles/theme.css` (for example `var(--accent-blue)`, `var(--small-font-size)`, `var(--space-2)` and `var(--radius-md)`). Stylelint enforces this for every stylesheet under `ui/` (`npm run lint:css`, part of `npm run lint`). The settings are in `stylelint.config.mjs`. Older stylesheets that still hold raw values are listed there in `LEGACY_STYLESHEETS`. That list only shrinks. Clean a file, then delete its line. Never add a file to it. A new or changed stylesheet must pass without an entry.

For exact behavior, read the code.
