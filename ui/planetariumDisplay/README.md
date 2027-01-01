# Planetarium

This folder holds the Planetarium display. It draws the sky above the observing site, finds targets and stars, and slews the telescope to them. It also sets the framing of a target for an observation, the plan for one target.

Terms are defined in the [glossary](../../documentation/Glossary.md). This document also defines each term the first time it appears.

## How it works

1. **Collect the objects.** The display reads the user's own targets and stars and adds the stars of the star catalogs. A star found in two of these is drawn once. At a zoomed view the faint stars come from the Gaia catalog on the computer, when it is there.
2. **Filter them.** The left column and the map follow the same filters, so the map shows what the list shows. The text in the search box changes only the list.
3. **Draw the sky.** The map turns each position on the sky into a position on the screen. It then draws the layers in order, with the images of the targets above the grid and under the markers and the stars. It draws again only when the sky has moved enough to see, and skips what is outside the view, which saves work.
4. **Follow the time.** The sky turns with the clock or with the time bar. When tracking is on, the map stays on one object and the horizon moves instead.
5. **Act on an object.** A click opens a card. It says when the object is up and, for a target of the library, what pictures and data it already has. Position numbers are behind its Details button. From there the user can plan the target or set its framing. The library works out the framing, and the display only draws it.

Slewing commands the telescope, so it is off while Ekos, the imaging program of KStars, controls the equipment.

The app pauses the map while another display is on screen. The view and the time are kept.

## Files

| Path | What it holds |
| --- | --- |
| `PlanetariumDisplay.tsx` | The display, the selected object and requests from other displays |
| `components/` | The sky map, the information card, the toolbar and the framing panel |
| `hooks/` | Reading and filtering the objects, the time, the mouse and keyboard, and the planning actions |
| `layers/` | One file for each thing drawn on the map, such as the stars, the grid, the target markers and the images |
| `webgl/` | The fast star drawing on the graphics card |
| `utils/` | Position and time calculations, finding the object under a click, smooth motion, and decoding the images without stopping the map |
| `styles/` | The stylesheets |
| `tests/` | The tests |

## Links

- [Planetarium in the user guide](../../documentation/user_interface/manual/planetarium.md)
- [Positions on the sky](../../documentation/basics/sky_positions.md)
- [Observation Manager](../observationManager/README.md)
- [Shared utilities](../common/utils/README.md), which explain how displays send requests to each other
