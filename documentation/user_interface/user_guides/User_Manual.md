# User manual

This manual describes every view and panel of the Astrometrics desktop app. It is a reference for controls and does not teach tasks. For a task walkthrough, see the [image processing tutorial](Image_Processing_and_Analysis_Tutorial.md). For telescope operation, see the [observatory control guide](Observatory_Control_and_Automation_Guide.md).

Each view section contains **Purpose**, **Layout**, **Controls**, **Related settings** and **Related guides**. Button and label names use the spelling shown in the app.

## Views at a glance

The app has seven views. The mode button in the status header switches between them.

| View | Function | Section |
| --- | --- | --- |
| Image Viewer | Shows the finished image of a target; edits its name and coordinates | [Image Viewer](#image-viewer) |
| Image Processing | Checks frames, stacks them and runs star analysis | [Image Processing](#image-processing) |
| Command Console | Runs Python commands and scripts; shows the documentation | [Command Console](#command-console) |
| Astronomy Manager | Shows the light curve and spectrum of each star | [Astronomy Manager](#astronomy-manager) |
| Planetarium | Shows the sky, finds objects and slews the telescope to them | [Planetarium](#planetarium) |
| Observatory Manager | Configures the mount, camera profiles, safety limits and calibration library; shows guiding | [Observatory Manager](#observatory-manager) |
| Observation Manager | Holds the library of observation packages; plans the session and shows its progress | [Observation Manager](#observation-manager) |

A light frame is one camera exposure file of the sky. A stack is the one image made by combining many frames. FITS is the standard file format for astronomy images.

## Window frame and status header

Every window has two bars at the top: the title bar and the status header.

### Title bar

The title bar shows the Astrometrics name and icon. It appears only when the window uses the app's own frame, and it hides in full-screen mode.

| Control | Function |
| --- | --- |
| Minimize window | Hides the window in the task bar |
| Maximize window or Restore window | Switches between full size and the earlier size. Double-clicking the bar does the same |
| Close window | Closes the window |

### Status header

The status header is visible in every view. It shows the mount state and switches views.

| Item | What it shows or does |
| --- | --- |
| Open settings button (three lines, left side) | Opens the [System Configuration dialog](#settings-dialog) |
| Mode button | Shows the name of the current view. Click it to open a menu of the enabled views |
| Pop-out button next to each view in the menu | Opens that view in a new window. It appears only in the desktop app |
| Colored dot and status text | The dot shows the mount connection. Green means connected. The text beside it reads, for example, Tracking, Not Tracking or Parked. The dot reads Checking… while the app is still connecting |
| TARGET | Name of the target the mount points at. It appears only when the mount reports one |
| CAM | Camera state, such as Idle or an exposure countdown, and the camera temperature when known |
| RA and DEC | Right ascension and declination: where the mount points on the sky |
| ALT and AZ | Altitude and azimuth: the same point as height above the horizon and compass direction |
| Thermometer and drop readouts | Outside temperature in °C and relative humidity in % |

A window narrower than 820 pixels hides CAM, ALT, AZ, temperature and humidity.

### Tray menu

The Astrometrics icon in the system tray opens a menu under the icon. The first lines show the observatory, the mount status, the target and where the mount points. They update about every five seconds.

| Item | Function |
| --- | --- |
| Status lines | Show the observatory, the mount (or Disconnected), the target, RA/Dec and Alt/Az. They cannot be clicked |
| Workspace items | Switch the main window to Image Viewer, Astronomy Manager, Planetarium, Image Processing, Observatory or Observation Mgr |
| Park | Sends the park command to the mount immediately. On failure, an error message states that the mount must be parked by hand |
| Open App | Brings the main window forward |
| Quit | Quits Astrometrics |

## Shared controls

Several views use the same lists and dialogs.

### Target list

The Image Viewer, Image Processing and Observatory Manager each have a target list on the left. It consists of two panels. In the Observatory Manager the panels are joined into one Targets panel with two tabs. The List tab opens first. It has the search box, the list and a line naming the filter in use, such as "Messier Catalog · Newest". The Filter tab has the catalog and camera choices and the A-Z and Newest sort. The filter choice persists when the List tab is selected again.

The three views share one selected target. A target selected in one view is selected in the others. The selection is restored at the next start. With no stored selection, or if the stored target no longer exists, the app selects the most recently imaged target that has a finished image. A filter or a night view in the Observatory Manager changes only the list, not the selected target.

| Control | Function |
| --- | --- |
| By catalog tab in Filter Targets | Lists the catalog choices: All Targets, Messier Catalog, NGC IC Catalog, Stars, Planets and No Image |
| By camera tab in Filter Targets | Lists your configured cameras with the number of targets each one imaged, plus All Cameras. The catalog and camera choices work together |
| A–Z and Newest | Sorts the list by name or by the most recently imaged |
| Search box | Filters the list by name or ID. Its hint reads Enter name or ID... |
| List rows | Click a row to select the target. A highlighted row means the telescope has a folder with the same name, which holds frames you have not downloaded |

### Add New Target dialog

The Observatory Manager and the Observation Manager open this dialog from their Add Target buttons.

| Field | Content |
| --- | --- |
| Target Name | Required. For example M42 |
| RA (Optional) | Right ascension, for example 05h 35m 17s |
| DEC (Optional) | Declination, for example -05d 23m 28s |

### FITS Header dialog

The Header Info buttons in Image Processing open this dialog. It lists the header of the chosen file. The header holds the notes the camera saved with the image, such as the exposure time. The table has the columns Keyword, Value and Comment. A Filter... box narrows the rows.

### Ingest From Telescope dialog

The Download Frames button in the Observatory Manager Controls panel (bottom left, next to Add Target and Slew to Target) and the Ingest frames button in the Observatory Manager Calibration Library open this dialog. It copies frames from the telescope's storage to the image library. Download Frames applies to the target selected in the list. When auto-download is on, new frames download automatically after each exposure. Guide logs download automatically every few minutes during imaging and once more after imaging stops, which keeps the past-night guiding views current.

| Item | Function |
| --- | --- |
| Target Name | The target the frames belong to. The name Calibration is for dark, bias and flat frames |
| Telescope | The telescope the frames came from |
| Files Found | Number of files in the matching folder on the telescope |
| File Selection | One check box per file. Select All and Deselect All change every box. Refresh reads the file list again |
| Dark Only, Bias Only and Flat Only | Appear when the target name is Calibration. Each one selects only that frame type |
| Start Ingestion | Starts the copy. It is hidden while a copy runs and after one finishes |
| Ingest Status | Shows Status, a progress line and a log |
| Start New | Appears after a copy finishes. It clears the dialog for another copy |
| Close | Closes the dialog |

When a copy finishes, the dialog closes by itself after about 1 s and the target is selected in the list.

## Image Viewer

![Image Viewer](assets/image_viewer.png)

**Purpose.** View the finished image of a target and maintain its catalog details.

**Layout.** Three columns. The left column is the [target list](#target-list). The center column shows the image. The right column shows target details and actions. Clicking the Filter Targets title hides the left column. Clicking the Information title hides the whole right column, including Target Controls. Clicking the remaining thin strip restores a column. The image expands into freed space. Both choices persist.

**Controls.**

| Control | Function |
| --- | --- |
| Image Viewer panel, center | Shows the processed image of the selected target. The image is already stretched, so the viewer does not stretch it again. Drag to move the image. Scroll the mouse wheel to zoom |
| Black and white / Color switch | Shows only for a target with a color picture, made from the colors of another stack of the same target. Color is shown first. Click Black and white to see the black-and-white picture |
| + and - | Zoom in and zoom out |
| Fit | Fits the whole image in the panel |
| 1:1 | Shows the image at actual size |
| Image Processing button | Opens the same target in the Image Processing view |
| Information panel, right | Shows Catalog ID, Common Name, Coordinates, Exposure Time, the camera and telescope, and the frame count for each filter and exposure length. Catalog ID and Common Name can be edited |
| Send to Phone | Sends the target's JPEG image to your phone through GSConnect. Your phone must be paired and connected in KDE Connect |
| Save Target | Saves your edits to the target's Catalog ID and Common Name |
| Delete Target | Deletes the target after you confirm in the Delete Target dialog |

**Related settings.** The Displays boxes in Settings > General turn this view on or off. See [General tab](#general-tab).

**Related guides.** [Image processing tutorial](Image_Processing_and_Analysis_Tutorial.md), which produces the image this view shows.

## Image Processing

![Image Processing](assets/image_processing.png)

**Purpose.** Check the frames of a target, stack them, and run star analysis on them.

**Layout.** Three columns. The left column is the [target list](#target-list). The center column holds the FITS Viewer above the File Browser. The right column holds the Frame Analysis panel above the Image Controls panel.

**Controls.**

The left column has two buttons under Target Controls. Clicking the Filter Targets title hides the whole left column and widens the viewer. Clicking the remaining thin strip restores it. Frame Analysis behaves the same way on the right: clicking its title also hides Image Controls, and clicking the strip restores both. Both choices persist.

| Control | Function |
| --- | --- |
| Save Target | Saves edits to the selected target |
| Delete Target | Deletes the selected target after you confirm |

The FITS Viewer header has these controls.

| Control | Function |
| --- | --- |
| FWHM and Rejected badge | Appears after analysis. FWHM is the width of a star's image at half its peak brightness, in pixels. The badge also shows how many frames were rejected |
| Stretch or Linear | Switches between the auto-stretched view and the linear view. The label shows the view in use. A stretch brightens faint detail |
| Astrometry | Shows or hides star names drawn over the image. On the stack, the first click names every star the star finder detected, as a job: Analyze Target shows it as running, and its Cancel button stops it. The stack is plate solved first if it has no solution. A circle marks a named star (its most familiar name, from SIMBAD when online and from Gaia otherwise), a dashed circle a detection with no catalog star, and a cross a catalog star the finder missed. The line beside the button gives the counts and any note. On a raw frame, it shows the target's catalog stars, and only when the frame has a plate solution; otherwise the line says why. Clicking a star then opens the star profile, with the star's name at the top |
| + and - | Zoom in and zoom out |
| Fit and 1:1 | Fit the image to the panel, or show actual size |
| Image Viewer button | Opens the same target in the Image Viewer |

Drag the image to move it. Scroll to zoom. Click a star label to open that star in the Astronomy Manager.

The File Browser toolbar and table have these controls.

| Control | Function |
| --- | --- |
| Camera picker | Opens a short menu of cameras. Pick one to see only its frames. All Cameras shows everything |
| Optic picker | Appears only when the target was imaged through more than one optic, which is one telescope or lens, told apart by its focal length. Each choice shows the focal length in millimeters and its frame count, such as "405 mm (21 frames)". All optics shows everything. The optic with the most frames is picked first |
| Search box | Filters frames. The ? button explains the syntax. Examples are `cam: zwo`, `iso > 800`, `exp >= 30`, `name includes dark` and `(iso > 100 && exp > 60)` |
| Header Info | Opens the FITS Header dialog for the selected file |
| Trash button with a count | Appears when frames are ticked. It deletes the ticked files after you confirm. Deleting cannot be undone |
| Header check box | Ticks or clears every listed frame |
| Row check box | Ticks one frame. Shift-click ticks a range |
| Column headings Filename, Date, Camera, Filter and Exp (s) | Click a heading to sort by it |
| Status column | Shows Included, Rejected or Outlier |
| Row click | Shows that frame in the FITS Viewer |
| Row right-click | Turns the Outlier flag on or off. Use it for a frame with cosmic ray hits or a satellite streak |

The Frame Analysis panel has two tabs, Analysis and Data.

| Item | What it shows or does |
| --- | --- |
| Analysis tab, status box | Reads Idle, Processing Active, Processing Successful or Processing Complete. It streams the log of the running job. Cancel stops a running stack |
| Analysis tab, Recent Jobs | Lists earlier jobs for the target with a type, a status and a date. Click a job to read its log. Console opens the Command Console. × dismisses the job after you confirm |
| Data tab, Final Stack and Spectral Stack | One row for each stack that exists. Header Info opens its header. View shows it in the FITS Viewer, and the button then reads Viewing |
| Data tab, Camera and lens | Shown only for a target with stacks from more than one camera or lens. A selection shows that stack in the FITS Viewer and sets the File Browser's camera and optic filters to that stack's camera and lens. Changing those filters afterward does not change the selected stack. Analyze Target, Post Process Target and the stack summary use the selected stack |
| Data tab, Total Exposure | The exposure time of the stack |
| Data tab, analysis results | Counts from the last analysis. A star analysis shows Total Images, Stars Found and Frames Processed. A spectrum analysis shows Total Images, Stars Processed and Spectra Extracted |
| Data tab, Session Frames | One row for each filter and exposure length. Session is the number of light frames. Library Match is the number of matching dark frames in the library, or Missing. The camera box narrows the table |

The Image Controls panel has these buttons.

| Control | Function |
| --- | --- |
| Analyze Target | Starts a star analysis. The arrow opens a menu that runs one stage: Astrometry, Photometry or Spectroscopy. It uses the ticked frames. With none ticked, it uses the final stack, then the shown file, then every listed frame. Spectral frames get spectrum extraction. Other frames get plate solving and photometry |
| Cancel | Replaces Analyze Target while an analysis runs |
| Stack Frames | Calibrates, aligns and combines the ticked frames. With none ticked, it uses every listed frame. Stack Frames is off when the frames come from more than one camera. The label then reads Stacking requires matching cameras. It is also off when the frames come from more than one optic, such as with All optics. The label then reads Pick one optic to stack, and the tooltip names the focal lengths. |
| Open Siril | Opens Siril for the target. Siril is the outside program that does the stacking |
| Summary lines | Show the selected Target, its Name and its Catalog ID |

**Related settings.** In Settings > Processing, set the astrometry.net API Key and the Siril Executable. In Settings > Advanced, set the local solver, the Siril Stack Weight and the Parallelism limits. See [Processing tab](#processing-tab) and [Advanced tab](#advanced-tab).

**Related guides.** [Image processing tutorial](Image_Processing_and_Analysis_Tutorial.md). Pipeline steps: [introduction pages](../../introduction/index.md).

## Command Console

**Purpose.** Run the Python API by hand or with an AI. Write and run scripts, run single lines and read the documentation.

**Layout.** The left column lists the saved scripts and the examples. Clicking the Scripts title folds the column to a thin strip that shows the name of the open script; clicking the strip restores it. The center holds the Editor with its toolbar and, below it, the Workspace table. The Terminal and Documentation tabs are to the right. Dividers resize the panels. Figures open in their own windows.

**Controls.**

| Control | Function |
| --- | --- |
| My scripts tab | Lists the scripts you saved, newest first. Click one to open it in the editor. The scripts are files in the `scripts` folder at the top of the code folder (the repository) |
| Examples tab | Lists the tutorial notebooks and example scripts, grouped by library (Astrometrics, Wayfinding). A badge shows each file's type: *.ipynb* for a Jupyter notebook, *.py* for a Python script. Long names wrap onto two lines. Click one to open it in the editor as a script |
| Search box | Filters the tab that is shown |
| Toolbar: Name | The file name the script is saved under. An example gets its own name with .py. In a narrow window the field gets narrower, so the toolbar stays on one row |
| Toolbar: Run | Runs the whole script. Ctrl+Enter in the editor does the same. Run is off while code runs |
| Toolbar: Save | Saves the script under the name. For an example the button reads Save as My Script and saves your own copy. Saving over another script asks first |
| Toolbar: New | Starts a new, empty script |
| Editor | Long lines wrap, so no horizontal scrolling is needed. Tab or Ctrl+Space completes a name the console knows, such as `astrometrics.` followed by a member. Names defined only by a script that has not run yet are not offered. A *Modified* badge beside the title means the editor holds unsaved changes. The same badge marks each script in My scripts or Examples with unsaved changes. Opening another script keeps the changes, and they return when the first script is opened again. They are kept until saved or until the app closes. Save removes the badge |
| Workspace | Lists the preloaded names first, then your variables: Name, Type, Shape / Size and Value / Description. It updates after each run. A cut-off cell shows its full text when you point at it. Click the Workspace title to fold it to its title bar, so the editor gets the height |
| Terminal tab | Runs one Python line at a time. Press Enter to run. Tab completes a name. Up and Down recall earlier lines. The commands below run in the terminal itself |
| Running line | While code runs, a line at the bottom of the terminal names the script (or *command* for a typed line), shows how long it has run, and says Ctrl+C to stop |
| Documentation tab | Shows a topic. Pick one from Topic. The search box searches every topic and lists the ones that hold the text. Ctrl+F finds text in the topic shown. Links between topics open inside the tab. `doc name` in the terminal opens a name's entry here |

**Terminal commands.** Each command is typed alone on a line. A variable with the same name still works in Python, because only the exact line matches.

| Command | Function |
| --- | --- |
| `clear` or `clear()` | Clears the terminal screen. Your variables stay |
| `clear('workspace')` | Clears your variables. The preloaded names stay |
| `doc name` or `doc(name)` | Opens the Documentation tab at the entry for that name, such as `doc get_rotation`, `doc TargetFrames.get_rotation` or `doc astrometrics.targets.frames.get_rotation`. When the name fits several entries, the terminal lists their full names. When it fits none, it suggests close names |
| Ctrl+C | Stops the code that is running. The terminal prints *Stopped.* and keeps every variable set before the stop. Code waiting inside one long call, such as a long `time.sleep`, stops when that call returns |

The top line of the terminal gives the Python version and these commands. `help` lists the preloaded names. `help(obj)` shows help on a name.

**Preloaded names.** The console defines these names at start:

| Name | What it is |
| --- | --- |
| `astrometrics`, `wayfinder` | The two libraries: processing and quality, and telescope control and planning |
| `np`, `plt`, `fits` | NumPy, Matplotlib and the FITS module of Astropy |
| `selection` | What is picked in Image Processing now. It is read-only and always current, also when Image Processing is in another window. It holds `target`, `path` (the stack or frame shown), `kind` (*stack* or *frame*), `star` and `set_at` (when it was picked). `target` is the library's target object, the same one `astrometrics.targets.get` gives, so you can pass it straight to a library call. The star is the one picked with the Astrometry overlay: `name`, `library_id`, `ra_deg` and `dec_deg` (often empty on a raw frame), and `x_px` and `y_px`, the column and row of its center in the file at `path`. Pixels count from 1, as the library and the Star Profile panel count. Type `selection` for a short summary. Fields are empty (`None`) when nothing is picked |
| `show(...)` | Opens something in the app when the run ends: `show(target="M 31")` opens the target in Image Processing, `show(target="M 31", star="Vega")` opens its stack with the star selected, `show(target="M 31", path=...)` shows that stack or frame (with no target, the target picked in Image Processing is used), and `show(star="Vega")` opens the star in the Astronomy Manager. `show` also takes `selection.target` and `selection.star`. `display="Astronomy Manager"` or `display="Image Processing"` picks the view. If another window shows that view, it shows the result; otherwise this window switches to it |
| `doc(...)` | Opens the Documentation tab at a name's entry, as the `doc name` command does. It also takes an object, such as `doc(astrometrics.targets.frames.get_rotation)` |

**Writing a script.** Put the work in a function that takes its inputs as parameters, such as `def measure_night(target, night):`. Use `selection`, `show`, `doc` and `print` only in the final lines that call the function. Such a function can move into the library almost unchanged; see the [library quick start](../../how_to/library_quick_start.md#4-moving-a-console-function-into-the-library). Scripts written by the AI companion follow the same rule.

**Related settings.** The Displays box for Command Console in Settings > General turns this view on or off.

**Related guides.** The [introduction pages](../../introduction/index.md) and the library documentation open from the Documentation tab.

## Astronomy Manager

![Astronomy Manager](assets/astronomy_manager.png)

**Purpose.** Inspect the light curve (brightness history) and the spectrum of each identified star.

**Layout.** Three columns. The left column selects a star. The center column shows the star summary and two plots. The right column holds the Timeline and Stellar Analysis panels. Selecting a target opens its most useful star: one with a spectrum first, then one with photometry, then the first star. A star selected manually is remembered for that target until the app closes.

**Controls.**

| Control | Function |
| --- | --- |
| By target and By spectral class | Browsing mode. By target lists targets. By spectral class lists star classes from O (hottest) to M (coolest) |
| Targets or Spectral classes list | Selects a target or a class. Each has a search box |
| Star list | Lists the stars for the selection. The title reads Stars in the target, Class and a letter, or All stars. S marks a star with a spectrum. P marks a star with photometry (brightness measurements). Prev and Next page through long lists |
| Star summary card | Shows the star name, spectral type and pattern badges, RA / Dec, Mag (a smaller value is brighter) and the Targets that contain the star. A target name opens that target in Image Processing with the Astrometry labels on |
| Locate in Planetarium | On the summary card. Centers the Planetarium on the star |
| Spectrum panel | Plots flux against wavelength. A click on the plot places a marker that shows the wavelength λ in Å (ångström; 1 Å is 0.1 nm). × removes a marker. A note appears when the measured range is smaller than the requested range |
| Hide Feature Lines | Shows or hides the labeled lines for spectral features. Shown only when the spectrum has features |
| Photometry panel | Plots brightness over time. Brighter is up when the data are magnitudes |
| Time Series and Phase-Folded | Shown when a period is known. Phase-Folded overlays the cycles |
| Timeline panel | Two sliders set the start and end of the time range shown in the plots. Text gives the range and the number of time points in it |
| Quality card | First card of the Stellar Analysis panel. It states how far the star's result can be trusted. Each statement has a kind word (Result for a finding such as a star class, or Warning, Recommendation, Limit or Not enough data), a confidence chip (Measured, Partly measured or Tentative) and one or two sentences. Show all lists more statements. A statement with cited frames has an Evidence button that opens the list of those frames in the Image Viewer. Each row has an Open image button. A row whose file cannot be found shows the reason. A calibration statement has Show in calibration library, which opens the [Observatory Manager](#observatory-manager) calibration row. Technical values are available through the library and the AI companion |
| Stellar Analysis panel | Shows results in sections: Light Curve, Stellar Classification, Glowing Gas, Emission Lines, Absorption Features and Repeating Patterns. Hovering over a result shows its meaning |
| Run period analysis | In the Period Search section. Searches the light curve for a regular rise and fall or a repeating dip. Shown only when the star has no result yet and enough measurements |

A plot without data collapses to a one-line note: No spectrum has been recorded for this star or No photometry has been recorded for this star.

**Related settings.** None. Results come from the analysis run in Image Processing.

**Related guides.** The [image processing tutorial](Image_Processing_and_Analysis_Tutorial.md) ends in this view. The method behind each result is in the [introduction pages](../../introduction/index.md).

## Planetarium

![Planetarium](assets/planetarium.png)

**Purpose.** Show the sky from the observing site, locate objects and slew the telescope to them.

**Layout.** The left column lists targets and stars. The center is the sky map, with a toolbar at the top right and a time bar at the bottom.

**Controls.**

| Control | Function |
| --- | --- |
| By target and By spectral class | Work as in the [Astronomy Manager](#astronomy-manager). Selecting a star centers the map on it at a 1° field |
| Layers menu | Check boxes for Stars, Constellations, Coordinate Grid, Deep Catalog, Ground Horizon and Tracking Risk Heatmap. The heatmap colors the sky by the likelihood of star trailing in the mount's tracking |
| Telescope and FOV Outline check boxes | Show the mount's pointing mark and the outline of the camera's field of view |
| Session menu | No Session Selected, All Sessions (Cumulative), or one dated session. A session draws its alignment points on the map. A click on a point opens a card with the pointing error, frame count, exposure total and drift charts |
| Date & Time button | Opens the Date and Time dialog. The Date and Time tab has arrows for year, month, day, hour, minute and second. The Julian Day tab moves in steps of 1.0 day. Reset to Now returns to the live sky |
| FOV readout | Field of view of the map in degrees |
| Mouse drag | Moves the view |
| Mouse wheel | Zooms between 0.05° and 135° |
| Arrow keys | Move the view by 10% of the field of view. Ctrl+Up and Ctrl+Down zoom |
| Click on an object | Selects the object and opens an information card |
| Right-click on an object | Opens a menu with the star ID and coordinates. Open in Astronomy Manager appears when the object has a spectrum or photometry. Slew Telescope Here appears when a mount is connected. It is greyed while Ekos controls the equipment, with a Why unavailable? button beside it |
| Information card | Lists Magnitude and Spectral Type for stars, RA/Dec in degrees and in hours-minutes-seconds, Alt/Az, Hour Angle and Rise/Set. View in Astronomy Manager appears for stars with data |
| Add to observation package | On the information card. Opens the target's planned or suggested package in the Observation Manager library, or creates an empty one. Works for any catalog star. A message reports the result, and a refusal appears under the button |
| Framing button and panel | Opens a panel for the selected target with Rows, Columns, Overlap (%) and a rotation. The panel lists the center and rotation of each panel, and the map outlines each panel. The library computes the values. The rotation is in degrees east of north, as Ekos and KStars give it |
| Send framing to package | In the Framing panel. Saves the center, rotation and panels in the target's package. Off, with the reason shown, until a target is selected and the panel list has panels |
| Time bar: play button | Starts and pauses the motion of the sky. While playing, a menu sets the speed: 1x, 5x, 25x, 100x or 1000x |
| Time bar: slider | Sets the time from 12 h before now to 12 h after. The label reads Live Time or the offset in hours |
| Equipment button | Shows the camera name and opens a panel with Telescope, Focal Length, Camera, Pixel Size, Sensor, `Plate Scale` and FOV. Only the camera can be changed there |
| Deep catalog prompt | Appears when the Gaia DR3 star catalog is missing or incomplete on this computer. It shows a command to run in a terminal. Copy copies it. Not now and Don't remind me hide the prompt |

**Related settings.** The Equipment tab in Settings holds the cameras and optics that the Equipment button lists. The Mount Hostname in the Observatory tab sets the mount location.

**Related guides.** The [observatory control guide](Observatory_Control_and_Automation_Guide.md) describes slewing to an object.

## Observatory Manager

![Observatory Manager](assets/observatory_manager.png)

**Purpose.** Set up and monitor the equipment: mount, camera profiles, safety limits, guiding, calibration library and connected INDI devices. INDI is the open standard for communication between software and astronomy hardware.

**Layout.** The left column holds the Session, Targets and Controls panels. The center column holds the control panels in rows: Telescope Control and Manual Guide (a square) on top, with Camera Profiles below them and the tall Calibration Library to their right; then Guiding Trends, with the Alignment and Guiding panel at the bottom. The right column holds the Devices and Device Properties panels. The page does not scroll. A panel too small for its content scrolls inside itself.

**Equipment control.** Ekos (the KStars imaging program) currently captures the frames, and the app only monitors. While Ekos is in control, controls that send a command to a device are greyed out. Panels that hold such controls show a Why unavailable? button in the title bar. Hovering over it, focusing it with the keyboard or clicking it shows the reason. The reason also appears on hover over the greyed controls. Panels that only show information, such as Guiding Trends, are unchanged.

**Past night view.** The Night menu in the Session panel, at the top of the left column, starts on Live. Below Live it lists each night that has data: the date, with the targets imaged that night. Selecting a night shows that night in the whole view. A line under the menu reads "Viewing the night of" and the date, and states that controls are live-only. Selecting Live restores the live view. The panels change as follows:

- Controls that command equipment or change the library are greyed out, not hidden: every tab of Telescope Control, Manual Guide, Slew to Target, Add Target, Download Frames, Ingest frames, Measure noise and the edit controls in Device Properties. Hovering over a greyed control shows the reason.
- Guiding Trends shows the guiding summary of that night.
- Alignment and Guiding lists only the alignment attempts of that night, or states that none were recorded. The Guiding target tab plots live guiding only, and states this.
- The Targets panel shows only the targets imaged that night. Each row gives the frame count and the number of warnings from that night's review.
- Devices and the other read-only panels continue to show live data.

The list of nights updates when a guide log download adds new guiding data.

**Controls.**

| Control | Function |
| --- | --- |
| Add Target | Opens the [Add New Target dialog](#add-new-target-dialog). Not a device command, so it stays on while Ekos is in control. Greyed in a past night view |
| Slew to Target | Moves the mount to the coordinates of the selected target. Greyed while Ekos is in control or when no target is selected |
| Start Alignment and Stop Alignment (Controls tab of Telescope Control) | Start and stop centering on the selected target by plate solving. Plate solving matches the stars in an image to a star catalog. Start Alignment is greyed while Ekos is in control or when no target is selected. A button that shows a spinner stops when its command fails or after 15 seconds |
| Tracking ON, Tracking OFF, PARK and UNPARK (Controls tab) | Tracking turns the mount's star tracking on or off. PARK sends the mount to its parked position. UNPARK releases it for use. Greyed while Ekos is in control |
| Start Capture and Stop Capture (Controls tab of Telescope Control) | Start Capture takes 60 second luminance light frames of the target the telescope points at, in sequence, until Stop Capture is pressed. Greyed, with the reason on hover, when the telescope points at no target. Stop Capture ends the run and cancels the exposure in progress. Frames already taken are kept. Parking or slewing the mount also stops a capture started by the app. A capture started in Ekos is never stopped from here. Greyed while Ekos is in control |
| Alignment and Guiding tabs of Telescope Control | The Alignment tab holds Accuracy and Settle. The Guiding tab holds Exposure (s), Gain, Start Guiding and Stop Guiding. Start Guiding sends the entered exposure and gain, and stays greyed while the exposure is empty or zero. A toast reports a failure to start or stop guiding. Tabs switch by click or arrow keys. Greyed while Ekos is in control |
| Camera Profiles | Under Recorded noise, a table gives the gain (electrons per analog-to-digital unit, one step of the stored pixel value) and the read noise (electrons) for each camera setting. The first column shows the camera name, with its setting (gain, offset, binning and temperature) on a second line. Each value has an Evidence word under it: Measured, Partly measured or Tentative (a datasheet or assumed value). A camera with no recorded noise reads Not measured |
| Measure noise | Button in the Camera Profiles title bar. Opens a form with a camera selection, Gain, Offset and Measure. The library reads flat and bias frames and shows the result. Nothing is saved until Save measurement is clicked and confirmed. Close or Escape closes the form and returns focus to the button |
| Manual Guide | Eight arrow buttons move the mount while held and stop on release. STOP halts all mount motion. The Slew Speed slider below the pad has four steps, from Min to Max: Guide, Centering, Find and Max. Greyed while Ekos is in control |
| Altitude and Hour angle tabs of Telescope Control | Show the name and saved limits of the active telescope. The Altitude tab holds Enable altitude limits, Minimum altitude and Maximum altitude. The Hour angle tab holds Enable hour angle limit, Maximum hour angle and Meridian flip after transit, in degrees. Apply safety limits, at the bottom of both tabs, saves both at once. It is on only after a value changes. It saves the limits for the active telescope, and a message reminds the user to copy the session into Ekos again, because Ekos keeps its own copy. The library refuses inconsistent limits, such as a minimum above the maximum, and the tab shows the reason. Apply is greyed while Ekos is in control. The tab reads No active telescope until a telescope is chosen in the Settings Equipment tab |
| Alignment and Guiding | One panel with two tabs. The Alignment tab is a table of recorded centering rounds with Time, Target, Status, dRA and dDEC in arcseconds. Time is the clock time for today, or the date and time for earlier nights. On a narrow window the Time column is hidden. The status symbols are ⟳ solving, ✓ aligned, ⚠ outside tolerance, ✗ failed and — idle; hovering over a symbol shows its word. The rows are the library's records as stored. In a past night view, the table lists only that night's attempts. The Guiding target tab is a bullseye chart of dRA against dDEC that fills the tab. Points near the center indicate good guiding |
| Guiding Trends | Plots guiding error over time. The check boxes dRA, dDEC, SNR, RMS and Pulses select the lines. The History slider sets 10 to 100 points. Both are in the title bar. While the mount is not guiding, the panel shows the summary of the most recent night with guiding data, titled Last night with guiding and the date, and returns to the plot when guiding data arrives. If no night has guiding data, the panel states this. In a past night view, the panel shows that night's summary, and the check boxes and slider are hidden. The summary gives the error per axis in arcseconds, the star widening, the share of lost guide frames, the count of large excursions, the notes from the guiding analysis and a table of the guiding runs. If a night cannot be summarized, the panel gives the reason |
| Calibration Library | The Camera picker opens a menu of cameras. The refresh button beside it reads the library again. A second line has three tabs, Darks, Biases and Flats, each with its count for that camera, such as Darks (25). The selected tab shows its table below, with room for at least four rows. The table scrolls inside the panel. Darks show Exposure, Offset, Temp, Count and Health. Biases show Gain, Offset, Count and Health. Flats show Filter, Gain, Offset, Count and Health. Health reads OK, Warning or Not checked for each set. Not checked means nothing could be judged, always with the reason, and does not indicate a good set. The health mark shows the reason in plain words and the files to inspect. The app measures new dark and bias frames in the background after ingest or download. Until that job finishes, a new set reads Not checked, and the panel reads the health again when the job ends. The first measurement of a large library is slow, and later ones are quick. Exposures under one second read in milliseconds, such as 10 ms. Longer ones read in seconds, such as 30 s. The Ingest frames button in the panel header opens the [Ingest From Telescope dialog](#ingest-from-telescope-dialog). Show in calibration library, from a quality statement, switches the panel to that camera and highlights the matching row, or states that no row matches |
| Devices | One button for each INDI device. Reads No INDI devices connected. when none are found |
| Device Properties | Lists the properties of the selected device and allows editing them |

The view has no Focuser or Filter Wheel panel. Ekos moves both.

**Related settings.** The Observatory tab in Settings holds the Mount Hostname, the INDI Port and the Available Filters. The Equipment tab holds the cameras and telescopes. See [Observatory tab](#observatory-tab).

**Related guides.** The [observatory control guide](Observatory_Control_and_Automation_Guide.md) contains every recipe for this view.

## Observation Manager

![Observation Manager](assets/observation_manager.png)

**Purpose.** Plan imaging. The view holds a library of observation packages, one for each target, edits one package at a time, places packages in tonight's session and shows the progress of the night.

An observation package is the plan for one target: a list of exposure rows (type, count, filter, exposure time and delay), the dither setting, and the framing sent from the Planetarium. An observation session is the ordered list of packages for one night. There is one session for each night. Sessions are currently set up manually, here and in Ekos. The app does not copy anything into Ekos.

**Layout.** The page does not scroll, and panels scroll inside themselves.

- Across the top: the Execution Queue.
- Left column: the Observation Packages library.
- Center: the package editor. On the left, the Image Planner (Exposures and Dither tabs) with the Image List below it; on the right, Last Image.
- Right column: Visible Targets.

One item is active at a time. Selecting a package in the library or a card in the Execution Queue clears the other selection.

**Execution Queue.**

| Control | Function |
| --- | --- |
| Queue cards | One card for each package in tonight's session, in order. A card shows the target name and total run time (such as 3 min) on one line, and the run state and frame progress on the next. It does not repeat the exposure rows. A click on a card or its pencil loads the package into the editor, where the Image List shows the rows. Cards can be dragged to reorder. × removes a card after confirmation. The row of cards scrolls sideways only when the cards exceed the window width. Move earlier and Move later buttons on each card change its place from the keyboard |
| Run state | A chip on each card: Imaging now, Not imaging, Done, Partly done, Not run or Progress unknown. The card of the package being imaged is marked as the current step. A progress bar reads, for example, 12 of 20 frames. A short note can follow. The library counts the frames, and the view shows the counts |
| as of | Time of the last progress read. The view reads again each minute, because frames arrive without a message |
| Imaging now | A package counts as imaging now when a frame for it arrived in the last few minutes. The state is read from the frames, because Ekos runs the queue |
| Checklist (N) | Opens a list of tasks before or during the night, such as taking flat frames. The library adds the items. A tick marks an item done and is saved |
| Start Imaging Session | Runs the queue with the app's own sequencer. A device command, so it is greyed while Ekos controls the equipment, with a Why unavailable? button beside it. Also off when the queue is empty. Currently the night is run in Ekos |
| Pause Session | Stops the queue after the package being imaged and keeps the rest. Start Imaging Session continues it. Stays available while Ekos controls the equipment, because it only ends the app's own queue loop |
| Stop Session | Asks for confirmation, then skips the packages not yet imaged and closes the session. It does not stop the mount or the guider; STOP in Manual Guide or Ekos does. A refusal appears as an error message in the strip |

**Observation Packages library.**

| Control | Function |
| --- | --- |
| Suggested, Planned and Complete tabs | Three lists, each with a count. Suggested packages come from the library. Planned packages are those created or kept by the user. A package is Complete when enough good frames have arrived for all its rows. If frames are later set aside and the rows are no longer met, it returns to Planned |
| New package | Opens a search box over the targets in the library. Selecting a target opens its planned package, else its suggested package. Only a target with neither gets a new, empty package. The library creates a target from a catalog name if it is not yet in the library, and refuses a name it cannot find |
| Add Target | Opens the [Add New Target dialog](#add-new-target-dialog), for a target not yet in the library. New package selects from the targets already there |
| Refresh suggestions | At the top of the Suggested tab. Asks the library to re-evaluate which targets need more frames. A line above the tabs reports that the refresh started, then the changes, for example Suggestions updated: 1 added. The app also refreshes after frames are measured and after a sync |
| Package card | Shows the target name. A suggested card also shows a confidence chip: Measured, Partly measured or Tentative. A click loads the card into the editor |
| Dismiss and Undo | On a suggested card. Dismiss hides the suggestion until the evidence behind it changes. A notice follows with Undo and Close |
| Reopen | On a complete card. Moves the package back to Planned, counting new frames only |
| Delete package | In the Image List title bar, for a library package. Asks for confirmation and cannot be undone |

Adding a package to the session makes it Planned. Suggestions update and delete themselves when the frames are no longer needed. If an open suggestion is removed by a refresh, the form stays open with a notice and a Save as planned package button.

**Package editor.**

| Control | Function |
| --- | --- |
| Image Planner: Type | Light, Dark, Flat or Bias |
| Image Planner: Exposures tab | Count, Filter, Exposure and Delay: the number of frames, the filter, the exposure time in seconds and the pause between frames in seconds. The Filter list holds the filters set in Settings, Observatory, Filters, by short name (for example L and SPEC). With none set, it offers None and states where to set them |
| Add to List | Adds the row to the package. While a row is edited, the button pair reads Update and Cancel |
| Test Image | Takes one frame with the current Type, Exposure and Filter. The Last Image panel shows it. A device command, so it is greyed while Ekos controls the equipment, with a Why unavailable? button beside it |
| Image Planner: Dither tab | Dither shifts the pointing slightly between frames. Dither between frames turns it on. Every sets the number of frames between shifts, and Scale sets the size of the shift in pixels. Both are greyed while dither is off |
| Image List | Lists the package's rows with #, Type, Count, Exposure, Delay and Filter, and a pencil and an × that edit and remove a row. Times read as 60 s, and the luminance filter reads L. With no rows, it directs the user to add one with the Image Planner |
| Add to Sequence | In the Image List title bar. Adds the edited package to tonight's session at the end of the Execution Queue. While a queued card is edited, Cancel and Modify replace this button |
| Last Image | Shows the newest captured frame. A button switches between the linear and the stretched view. The frame updates when a capture ends |

With no package selected, the view opens the first package in the Planned list (or the first Suggested or Complete one if none is planned), so the editor panels are not empty. They read Choose a package or New package only when the library has no packages. The editor has no framing controls. Framing comes from the [Planetarium](#planetarium).

**Visible Targets.** A table with Target, Alt, Az and Until (UTC) for the targets now above the horizon. Until (UTC) is the time of day, in UTC, when the target sets, or Circumpolar. A long name is truncated; hovering over it shows the full name. A click on a row, or Enter on it, opens the package of that target. It works like New package: it opens the existing planned or suggested package, and creates an empty one only if the target has neither.

**Excluded content.** Target quality statements are not shown here. They are available through the library and the AI companion. The view has no target status table, mosaic planner or calibration library. The calibration library is in the Observatory Manager.

**Related settings.** The Available Filters in Settings > Observatory should match the filters in the wheel.

**Related guides.** The [observatory control guide](Observatory_Control_and_Automation_Guide.md) has the recipes for test frames and sequences.

## Settings dialog

The Open settings button in the status header opens the System Configuration dialog. It has five tabs on the left. Revert reloads the saved values. Save writes the changes and closes the dialog. A click outside the dialog or the close button leaves without saving.

### General tab

| Setting | Content |
| --- | --- |
| Enable Secondary Window | Opens a second window |
| Secondary Window Display | The view shown in the second window |
| Displays check boxes | One box for each view. A cleared box hides that view from the mode menu |
| Library Path | The folder of the image library. Captured frames are stored in a `frames` folder inside it |
| Reindex Library | Scans all local folders of lights, darks, flats and biases, and updates the index files |
| Keep Log Lines (days) | Retention of info and debug log lines (30 by default). 0 keeps them indefinitely |
| Keep Warnings and Errors (days) | Retention of warning and error log lines (180 by default). 0 keeps them indefinitely |

### Observatory tab

| Setting | Content |
| --- | --- |
| Mount Hostname | The computer name or address where the INDI server runs |
| INDI Port | The port of the INDI server |
| `Remote Pictures Path` | The folder on the telescope computer that holds captured frames |
| Minimum Altitude (deg) and Maximum Altitude (deg) | Altitude limits for observing |
| Available Filters | Filter names separated by commas. They should match the filters in the wheel |
| Allow Telescope Commands (Disable Safe Mode) | Permits the app to command the telescope (controller mode). Without it the app only monitors and computes (monitoring mode). The change takes effect when ticked, without Save. A message lists any part that is not yet eligible |

### Equipment tab

Each list has an Add box and a Remove button for every entry.

| List | Fields |
| --- | --- |
| Optics | Focal Length (mm), Focal Ratio |
| Setups | Camera, Optic |
| Cameras | Name, Name Aliases, Record Name, Pixel Size (μm), Sensor Width (px), Sensor Height (px), Grating Distance (mm), Sensor Min Wavelength (nm), Sensor Max Wavelength (nm), Default ISO |

Each camera also shows read-only Calibration Data: Clip Ceiling (ADU), Saturation Threshold (ADU) and Photometric Linearity Limit (ADU). The values come from running calibration. ADU is the unit of a pixel's raw value.

### Processing tab

| Setting | Content |
| --- | --- |
| astrometry.net API Key | Key for the online plate solver. Plate solving requires it or a separately installed local solver |
| Siril Executable | The Siril command, for example `siril-cli` for an apt install |

### Advanced tab

Install-time and speed settings, rarely changed.

| Setting | Content |
| --- | --- |
| Index Path | Folder of the index files for the local plate solver |
| Autoindex | Turns on automatic index choice for the local solver |
| CPU Limit (seconds) | Time limit for the local solver |
| Stack Weight | Blank unless Siril came from Flatpak. The value `wfwhm` weights frames by measured star sharpness |
| Workers per Job | Maximum processes for one job. A number, or auto to choose from the processor cores and free memory |
| Max Concurrent Jobs | Maximum number of heavy jobs at once. Stacking, photometry and spectroscopy share it. A target batch still runs one target at a time |
| Worker Niceness | Degree to which worker processes yield to other programs |

## Related pages

- [Image processing tutorial](Image_Processing_and_Analysis_Tutorial.md)
- [Observatory control guide](Observatory_Control_and_Automation_Guide.md)
- [First session](../../Getting_Started.md)
- [Introduction to the pipelines](../../introduction/index.md)
