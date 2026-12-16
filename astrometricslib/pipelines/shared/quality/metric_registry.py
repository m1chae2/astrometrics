"""The one registry of every declared quality metric.

The registry gathers the shared frame metrics and the metrics that each
pipeline declares in its own ``metrics.py``. It is built once, is read-only,
and refuses a duplicate name. Readers such as `wayfindinglib`, the backend and
the MCP servers use it to interpret stored measurements.

The tuple `PIPELINES_WITH_METRICS` lists the pipeline folders that must each
contribute a ``metrics.py``. A static test checks that the list matches the
folders on disk, so a new pipeline cannot be forgotten.

A pipeline may also declare a ``<PIPELINE>_PRODUCT_METRICS`` tuple: the
metrics that are fields of a product's ``quality`` group (see
`QualityProduct`). The registry holds them too, and refuses a product with no
headline or with more than one.
"""

import importlib
from collections.abc import Mapping
from functools import cache
from types import MappingProxyType

from astrometricslib.models.quality.metric_spec import MetricSpec, QualityProduct
from astrometricslib.pipelines.shared.quality.metrics import (
    CALIBRATION_FRAME_METRICS,
    DARK_DEFECT_METRICS,
    FRAME_METRICS,
)

# The units that a metric declaration may use. "" is a unitless ratio.
# Convention for rates: the unit is written "1/d" (per day) and the metric
# name ends in "_per_day" (for example
# ``photometry.window_alias_1_frequency_per_day``); the name spells the unit
# out and the declaration uses the short form.
KNOWN_UNITS: frozenset[str] = frozenset({
    "adu",
    "px",
    "px/h",
    "arcsec",
    "arcsec/px",
    "fraction",
    "count",
    "degC",
    "deg",
    "s",
    "e-",
    "e-/s/px",
    "mag",
    "mag/arcsec2",
    "angstrom",
    "stack_unit",
    "stack_unit^2",
    "stack_unit/adu",
    "1/d",
    "",
})

# Every pipeline folder that must contribute a metrics.py with a
# <PIPELINE>_METRICS tuple.
PIPELINES_WITH_METRICS: tuple[str, ...] = (
    "stacking",
    "astrometry",
    "photometry",
    "spectroscopy",
    "asteroid_detection",
)


class MetricRegistry:
    """A read-only collection of metric declarations, looked up by name.

    Parameters
    ----------
    specs : `tuple` of `MetricSpec`
        Every declaration to register.

    Raises
    ------
    ValueError
        If two declarations share a name, or a product does not have exactly
        one headline metric.
    """

    def __init__(self, specs: tuple[MetricSpec, ...]) -> None:
        by_name: dict[str, MetricSpec] = {}
        for spec in specs:
            if spec.name in by_name:
                raise ValueError(f"Duplicate metric name: {spec.name}")
            by_name[spec.name] = spec
        self._by_name: Mapping[str, MetricSpec] = MappingProxyType(by_name)
        headlines = {product: [] for product in QualityProduct}
        for spec in specs:
            if spec.is_headline and spec.product is not None:
                headlines[spec.product].append(spec.name)
        for product, names in headlines.items():
            if len(names) > 1:
                raise ValueError(f"Product {product.value} has more than one headline metric: {names}")
            if not names and self.product_metrics(product):
                raise ValueError(f"Product {product.value} has metrics but no headline metric.")

    def get(self, name: str) -> MetricSpec:
        """Return the declaration with the given name.

        Parameters
        ----------
        name : `str`
            A registered metric name.

        Returns
        -------
        spec : `MetricSpec`
            The declaration.

        """
        return self._by_name[name]

    def names(self) -> tuple[str, ...]:
        """List every registered metric name.

        Returns
        -------
        names : `tuple` of `str`
            The names, in declaration order.
        """
        return tuple(self._by_name)

    def product_metrics(self, product: QualityProduct) -> tuple[MetricSpec, ...]:
        """List the metrics that are fields of one product's quality group.

        Parameters
        ----------
        product : `QualityProduct`
            The product.

        Returns
        -------
        specs : `tuple` of `MetricSpec`
            The product's declarations, in declaration order.
        """
        return tuple(spec for spec in self._by_name.values() if spec.product == product)

    def all(self) -> tuple[MetricSpec, ...]:
        """List every declaration.

        Returns
        -------
        specs : `tuple` of `MetricSpec`
            The declarations, in declaration order.
        """
        return tuple(self._by_name.values())


def load_pipeline_metrics(pipeline: str) -> tuple[MetricSpec, ...]:
    """Load the declarations from one pipeline's ``metrics.py``.

    Parameters
    ----------
    pipeline : `str`
        The pipeline folder name, such as ``"stacking"``.

    Returns
    -------
    specs : `tuple` of `MetricSpec`
        The pipeline's ``<PIPELINE>_METRICS`` tuple.
    """
    module = importlib.import_module(f"astrometricslib.pipelines.{pipeline}.metrics")
    return tuple(getattr(module, f"{pipeline.upper()}_METRICS"))


def load_pipeline_product_metrics(pipeline: str) -> tuple[MetricSpec, ...]:
    """Load the product quality metrics from one pipeline's ``metrics.py``.

    Parameters
    ----------
    pipeline : `str`
        The pipeline folder name, such as ``"photometry"``.

    Returns
    -------
    specs : `tuple` of `MetricSpec`
        The pipeline's ``<PIPELINE>_PRODUCT_METRICS`` tuple, empty when the
        pipeline declares none.
    """
    module = importlib.import_module(f"astrometricslib.pipelines.{pipeline}.metrics")
    return tuple(getattr(module, f"{pipeline.upper()}_PRODUCT_METRICS", ()))


@cache
def get_metric_registry() -> MetricRegistry:
    """Build the registry once and return it.

    Returns
    -------
    registry : `MetricRegistry`
        The registry of the frame metrics and every pipeline's metrics.
    """
    # Imported here: `frame_notices` needs `notices`, which needs this module.
    from astrometricslib.pipelines.shared.quality.frame_notices import FRAME_NOTICE_METRICS

    specs = [*FRAME_METRICS, *CALIBRATION_FRAME_METRICS, *DARK_DEFECT_METRICS, *FRAME_NOTICE_METRICS]
    for pipeline in PIPELINES_WITH_METRICS:
        specs.extend(load_pipeline_metrics(pipeline))
        specs.extend(load_pipeline_product_metrics(pipeline))
    return MetricRegistry(tuple(specs))


def metrics() -> tuple[MetricSpec, ...]:
    """Return every declared metric.

    Returns
    -------
    specs : `tuple` of `MetricSpec`
        All declarations, in declaration order.
    """
    return get_metric_registry().all()
