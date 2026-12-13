# Command Console

The Command Console runs Python code against the two libraries of the project, `astrometricslib` and `wayfindinglib`. It writes and runs scripts, runs single lines and shows the documentation. An AI assistant can add scripts to the saved list for the user to review and run. The [library guide](../../api/using_the_libraries.md) describes the libraries. This page describes the layout of the Command Console, its controls, the terminal commands, the preloaded names, how to write a script and the related settings.

## Layout

The left column lists the saved scripts and the examples. Clicking the Scripts title folds the column to a thin strip, and clicking the strip restores it. The center holds the Editor with its toolbar and, below it, the Workspace table. The Terminal and Documentation tabs are to the right. Dividers resize the panels. Figures open in their own windows.

## Controls

| Control | Action |
| --- | --- |
| My scripts tab | Lists the saved scripts, newest first. Click one to open it in the editor |
| Examples tab | Lists the tutorial notebooks and example scripts, grouped by library. Click one to open it in the editor as a script |
| Search box | Filters the tab that is shown |
| Toolbar: Name | The file name the script is saved under |
| Toolbar: Run | Runs the whole script. Ctrl+Enter in the editor does the same |
| Toolbar: Save | Saves the script under the name. For an example the button reads Save as My Script and saves a copy. Saving over another script asks first |
| Toolbar: New | Starts a new, empty script |
| Editor | Tab or Ctrl+Space completes a name the console knows. A *Modified* badge marks unsaved changes. They are kept until saved or until the app closes |
| Workspace | Lists the preloaded names first, then the variables, with Name, Type, Shape / Size and Value / Description. It updates after each run. Click the Workspace title to fold it |
| Terminal tab | Runs one Python line at a time. Press Enter to run. Tab completes a name. Up and Down recall earlier lines |
| Documentation tab | Shows a topic. Pick one from Topic. The search box searches every topic. Ctrl+F finds text in the topic shown |

While code runs, a line at the bottom of the terminal shows how long it has run.

## Terminal commands

Type each command alone on a line.

| Control | Action |
| --- | --- |
| `clear` or `clear()` | Clears the terminal screen. Variables stay |
| `clear('workspace')` | Clears the variables. The preloaded names stay |
| `doc name` or `doc(name)` | Opens the Documentation tab at the entry for that name, such as `doc get_rotation`. When the name fits several entries, the terminal lists their full names |
| Ctrl+C | Stops the code that is running. Variables set before the stop are kept |

`help` lists the preloaded names. `help(obj)` shows help on a name.

## Preloaded names

| Name | What it is |
| --- | --- |
| `astrometrics`, `wayfinder` | The objects for `astrometricslib` (processing and quality) and `wayfindinglib` (telescope control and planning) |
| `np`, `plt`, `fits` | NumPy, Matplotlib and the FITS module of Astropy |
| `selection` | What is picked in Image Processing now. It is read-only. It holds `target`, `path`, `kind` (*stack* or *frame*) and `star`. Fields are `None` when nothing is picked. Type `selection` for a short summary |
| `show(...)` | Opens something in the app when the run ends. For example, `show(target="M 31")` opens the target in Image Processing, and `show(star="Vega")` opens the star in the Astronomy Manager |

## Writing a script

A script is ordinary Python. The names `selection`, `show` and `doc` exist only in the console, so a script that uses them does not run outside the app.

## Related settings

- [Displays check boxes](settings.md#general-tab)

## Summary

- The Command Console runs Python code against `astrometricslib` and `wayfindinglib`.
- The editor, the workspace table, the terminal and the documentation share one view.
- Terminal commands and preloaded names give quick access to the data and the documentation.
- A script is ordinary Python, except for the names that exist only in the console.

## Related pages

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Using the libraries](../../api/using_the_libraries.md)
- [Stacking](../../pipelines/stacking.md)
