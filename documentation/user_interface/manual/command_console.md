# Command Console

The Command Console runs the Python API by hand or with an AI. It writes and runs scripts, runs single lines and shows the documentation.

## Layout

The left column lists the saved scripts and the examples. Clicking the Scripts title folds the column to a thin strip, and clicking the strip restores it. The center holds the Editor with its toolbar and, below it, the Workspace table. The Terminal and Documentation tabs are to the right. Dividers resize the panels. Figures open in their own windows.

## Controls

| Control | Function |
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

While code runs, a line at the bottom of the terminal shows how long it has run and says Ctrl+C to stop.

## Terminal commands

Type each command alone on a line.

| Command | Function |
| --- | --- |
| `clear` or `clear()` | Clears the terminal screen. Variables stay |
| `clear('workspace')` | Clears the variables. The preloaded names stay |
| `doc name` or `doc(name)` | Opens the Documentation tab at the entry for that name, such as `doc get_rotation`. When the name fits several entries, the terminal lists their full names |
| Ctrl+C | Stops the code that is running. Variables set before the stop are kept |

`help` lists the preloaded names. `help(obj)` shows help on a name.

## Preloaded names

| Name | What it is |
| --- | --- |
| `astrometrics`, `wayfinder` | The two libraries: processing and quality, and telescope control and planning |
| `np`, `plt`, `fits` | NumPy, Matplotlib and the FITS module of Astropy |
| `selection` | What is picked in Image Processing now. It is read-only. It holds `target`, `path`, `kind` (*stack* or *frame*) and `star`. Fields are `None` when nothing is picked. Type `selection` for a short summary |
| `show(...)` | Opens something in the app when the run ends. For example, `show(target="M 31")` opens the target in Image Processing, and `show(star="Vega")` opens the star in the Astronomy Manager |
| `doc(...)` | Opens the Documentation tab at a name's entry. It also takes an object |

## Writing a script

Put the work in a function that takes its inputs as parameters, such as `def measure_night(target, night):`. Use `selection`, `show`, `doc` and `print` only in the final lines that call the function. Such a function can move into the library almost unchanged.

## Related settings

The Displays box for Command Console in Settings > General turns this view on or off.

## Related pages

- [Window and views](window.md)
- [Image Processing](image_processing.md)
- [Stacking](../../pipelines/stacking.md)
