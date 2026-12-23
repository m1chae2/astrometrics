.. ==============================================================================
.. Purpose: API Reference documentation for wayfindinglib using automodapi.
.. One section for the package root and each public module, one for each
.. sub-API, then the fields of the results the calls return (built by the
.. library-result-fields directive, build/documentation/library_result_fields.py).
.. ==============================================================================

Wayfinding Library (``wayfindinglib``)
======================================

The package root
----------------

.. automodapi:: wayfindinglib
   :no-inheritance-diagram:

Errors: ``wayfindinglib.exceptions``
------------------------------------

.. automodapi:: wayfindinglib.exceptions
   :no-inheritance-diagram:

Reports: ``wayfindinglib.reports``
----------------------------------

.. automodapi:: wayfindinglib.reports
   :no-inheritance-diagram:

Ekos logs: ``wayfindinglib.logs``
---------------------------------

.. automodapi:: wayfindinglib.logs
   :no-inheritance-diagram:

Observatory API
---------------

.. automodapi:: wayfindinglib.api.observatory.observatory
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.mount
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.imaging
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.guiding
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.remote
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.safety
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.equipment
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.observatory.performance
   :no-inheritance-diagram:

Observation planning API
------------------------

.. automodapi:: wayfindinglib.api.planner
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.planner.packages
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.planner.observations
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.planner.sky
   :no-inheritance-diagram:

.. automodapi:: wayfindinglib.api.planner.catalogs
   :no-inheritance-diagram:

Observation execution API
-------------------------

.. automodapi:: wayfindinglib.api.execution
   :no-inheritance-diagram:

Result fields
-------------

.. library-result-fields:: wayfindinglib
