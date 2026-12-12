.. ==============================================================================
.. Purpose: Main entry point of the Astrometrics Sphinx documentation portal.
.. The root toctree lists only the three section pages (introduction/index,
.. using_the_app, developers/index), so the top navigation bar shows the
.. sections and each section page lists its own pages. Every page must be in
.. exactly one toctree (sphinx-build -W and
.. astrometricslib/test/test_documentation_site.py).
.. ==============================================================================

Astrometrics documentation
==========================

Astrometrics is a desktop application and a pair of Python libraries for astrophotography. It plans observing nights, controls the telescope, and processes images into stacked pictures, star positions, brightness measurements and spectra.

.. grid:: 1 1 3 3
    :gutter: 3

    .. grid-item-card:: Introduction
        :link: introduction/index
        :link-type: doc

        The concepts behind each processing step, and the data the app keeps.

    .. grid-item-card:: Using the app
        :link: using_the_app
        :link-type: doc

        Installation, a first session, the processing tutorial, observatory control and the user manual.

    .. grid-item-card:: For developers
        :link: developers/index
        :link-type: doc

        How the code is organized, the Python library, the API reference and the parameter tables.

.. toctree::
   :hidden:

   introduction/index
   using_the_app
   developers/index
