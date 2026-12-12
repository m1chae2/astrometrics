.. ==============================================================================
.. Purpose: Main entry point of the Astrometrics Sphinx documentation portal.
.. The root page holds one captioned toctree per section (Introduction,
.. Astronomy basics, Pipelines, Observatory, Desktop user guide, Tutorials,
.. Python libraries), so the left navigation panel
.. lists every page under its section heading. Each card links to the first
.. page of a section. Every page must be in exactly one toctree
.. (sphinx-build -W and astrometricslib/test/test_documentation_site.py).
.. ==============================================================================

Astrometrics documentation
==========================

Astrometrics is a desktop application and a pair of Python libraries for astrophotography. It plans observing nights, controls the telescope, and processes images into stacked pictures, star positions, brightness measurements and spectra.

.. grid:: 1 2 3 3
    :gutter: 3

    .. grid-item-card:: Introduction
        :link: introduction/overview
        :link-type: doc

        An overview of the app and the data it keeps.

    .. grid-item-card:: Astronomy basics
        :link: basics/images_and_calibration
        :link-type: doc

        The astronomy terms used in the app, in plain language.

    .. grid-item-card:: Pipelines
        :link: pipelines/stacking
        :link-type: doc

        What each processing pipeline does and how it works.

    .. grid-item-card:: Desktop user guide
        :link: Installation
        :link-type: doc

        Installation, a first session and every view of the app.

    .. grid-item-card:: Tutorials
        :link: tutorials/stacking_images
        :link-type: doc

        Projects from raw frames to a stacked image, star names, a light curve and a spectrum.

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
   Glossary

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
   user_interface/user_guides/Observatory_Control_and_Automation_Guide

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
