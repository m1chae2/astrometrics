.. ==============================================================================
.. Purpose: Main entry point of the Astrometrics Sphinx documentation portal.
.. The root page holds one captioned toctree per section (Introduction,
.. Pipelines, Observatory, Desktop user guide, Tutorials, API), so the left navigation panel
.. lists every page under its section heading. The section pages linked from
.. the cards are orphans. Every page must be in exactly one toctree
.. (sphinx-build -W and astrometricslib/test/test_documentation_site.py).
.. ==============================================================================

Astrometrics documentation
==========================

Astrometrics is a desktop application and a pair of Python libraries for astrophotography. It plans observing nights, controls the telescope, and processes images into stacked pictures, star positions, brightness measurements and spectra.

.. grid:: 1 2 2 4
    :gutter: 3

    .. grid-item-card:: Introduction
        :link: introduction/index
        :link-type: doc

        An overview of the app, the data it keeps, what each pipeline does, and how quality is checked.

    .. grid-item-card:: Desktop user guide
        :link: desktop_user_guide
        :link-type: doc

        Installation, a first session and the user manual.

    .. grid-item-card:: Tutorials
        :link: tutorials
        :link-type: doc

        The image processing tutorial, the library quick start and the notebooks.

    .. grid-item-card:: API
        :link: api/index
        :link-type: doc

        Code structure, the reference for both libraries, and the parameter tables.

.. toctree::
   :caption: Introduction
   :hidden:

   introduction/overview
   introduction/stored_data
   introduction/judging_quality
   Glossary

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
   user_interface/user_guides/User_Manual

.. toctree::
   :caption: Tutorials
   :hidden:

   user_interface/user_guides/Image_Processing_and_Analysis_Tutorial
   how_to/library_quick_start
   notebooks/index

.. toctree::
   :caption: API
   :hidden:

   api/code_structure
   api/astrometricslib
   api/wayfindinglib
   api/parameters
