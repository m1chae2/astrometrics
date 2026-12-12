"""Purpose: Run a pytest session with lazy imports on.

Description: Start pytest with ``-p backend.lazy_imports_plugin``. Importing
this module turns lazy imports on (see `backend.lazy_imports`) before pytest
reads any ``conftest.py``, so the tests import the code the way the running
backend does. A test that fails only in this mode points to a package that
belongs in `backend.lazy_imports.EAGER_PACKAGES`. On a Python without lazy
imports it does nothing.
"""

from backend.lazy_imports import enable

enable()
