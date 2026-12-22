# Visualization

This folder draws pictures and charts of stored results: star fields, light curves (brightness over time), spectra, asteroid tracks and the focus of the telescope. Scripts and notebooks use it. It shows what the pipelines measured and works out no new science results. The values drawn come from our own measurements. The catalog only helps to choose the stars: the brightest come first, and star clusters are left out.

Terms are defined in the [glossary](../../documentation/Glossary.md).

| Folder or file | Purpose |
| --- | --- |
| `helpers.py` | Draws the charts of a target or a star |
| `image_display.py` | Draws one image, with the found or named stars marked on it |
| `focus_plots.py` | Draws how sharp the stars were against the focuser's temperature and position |
| `sky_placement.py` | Finds where a stack picture lies on the sky, for the Planetarium. The picture must have a plate solution, because the telescope's own pointing is too rough |
| `star_field_visualization.py`, `interaction_handler.py` | The star field that reacts to the mouse |
| [`layers/`](layers/README.md) | The things drawn on top of the star field |
| `star_values.py` | Reads the values to draw from a star's records |
| `geometry.py`, `visualization_config.py` | Turned boxes and lines, and the shared colors and sizes |

## Related pages

- [Using the libraries](../../documentation/api/using_the_libraries.md)
- [Public interface](../api/README.md)
