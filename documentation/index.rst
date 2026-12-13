.. ==============================================================================
.. Purpose: Main entry point of the Astrometrics Sphinx documentation portal.
.. The root page holds one captioned toctree per section (Introduction,
.. Astronomy basics, Pipelines, Observatory, Desktop user guide, Tutorials,
.. Python libraries), so the left navigation panel
.. lists every page under its section heading. Each card links to the first
.. page of a section: Introduction on its own as the starting point, then the
.. other six in even rows. Every page must be in exactly one toctree
.. (sphinx-build -W and astrometricslib/test/test_documentation_site.py).
.. ==============================================================================

Astrometrics documentation
==========================

Astrometrics is a desktop application and a pair of Python libraries for astrophotography. It plans observing sessions, controls the telescope, and processes frames into stacked images, plate solutions, brightness measurements and spectra.

.. grid:: 1
    :gutter: 3

    .. grid-item-card:: Introduction
        :link: introduction/overview
        :link-type: doc

        Start here: the app, the data it stores and its quality checks.

.. grid:: 1 2 2 3
    :gutter: 3

    .. grid-item-card:: Astronomy basics
        :link: basics/images_and_calibration
        :link-type: doc

        The astronomy concepts behind the app, in plain language.

    .. grid-item-card:: Pipelines
        :link: pipelines/stacking
        :link-type: doc

        What each processing pipeline does and how it works in general.

    .. grid-item-card:: Observatory
        :link: observatory/planning_control_review
        :link-type: doc

        Planning, controlling the telescope and reviewing the results.

    .. grid-item-card:: Desktop user guide
        :link: Installation
        :link-type: doc

        Installation, a first session and one page for each view of the app.

    .. grid-item-card:: Tutorials
        :link: tutorials/stacking_images
        :link-type: doc

        Projects that lead from frames to a stacked image, star names, a light curve and a spectrum.

    .. grid-item-card:: Python libraries
        :link: api/using_the_libraries
        :link-type: doc

        The Python entry points of both libraries, with examples.

.. toctree::
   :caption: Introduction
   :hidden:

   introduction/overview
   introduction/stored_data
   introduction/judging_quality

.. toctree::
   :caption: Astronomy basics
   :hidden:

   basics/images_and_calibration
   basics/sky_positions
   basics/brightness
   basics/spectra
   basics/moving_objects

.. toctree::
   :caption: Pipelines
   :hidden:

   pipelines/stacking
   pipelines/astrometry
   pipelines/photometry
   pipelines/spectroscopy
   pipelines/asteroid_detection

.. toctree::
   :caption: Observatory
   :hidden:

   observatory/planning_control_review

.. toctree::
   :caption: Desktop user guide
   :hidden:

   Installation
   Getting_Started
   user_interface/manual/window
   user_interface/manual/image_viewer
   user_interface/manual/image_processing
   user_interface/manual/command_console
   user_interface/manual/astronomy_manager
   user_interface/manual/planetarium
   user_interface/manual/observatory_manager
   user_interface/manual/observation_manager
   user_interface/manual/settings

.. toctree::
   :caption: Tutorials
   :hidden:

   tutorials/stacking_images
   tutorials/identifying_stars
   tutorials/measuring_a_variable_star
   tutorials/recording_a_spectrum
   notebooks/index

.. toctree::
   :caption: Python libraries
   :hidden:

   api/using_the_libraries
   api/astrometricslib
   api/wayfindinglib

.. The Glossary serves every section, so it comes last, outside the groups.
.. Every section PDF also carries it as an appendix (latex_appendices in conf.py).

.. toctree::
   :hidden:

   Glossary
