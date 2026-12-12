.. ==============================================================================
.. Purpose: Main entry point of the Astrometrics Sphinx documentation portal.
.. The root toctree lists only the four section pages (introduction/index,
.. desktop_user_guide, tutorials, api/index), so the top navigation bar shows
.. the sections and each section page lists its own pages. Every page must be
.. in exactly one toctree (sphinx-build -W and
.. astrometricslib/test/test_documentation_site.py).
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

        Installation, a first session, observatory control and the user manual.

    .. grid-item-card:: Tutorials
        :link: tutorials
        :link-type: doc

        The image processing tutorial, the library quick start and the notebooks.

    .. grid-item-card:: API
        :link: api/index
        :link-type: doc

        How the code fits together, the reference for both libraries, and the parameter tables.

.. toctree::
   :hidden:

   introduction/index
   desktop_user_guide
   tutorials
   api/index
