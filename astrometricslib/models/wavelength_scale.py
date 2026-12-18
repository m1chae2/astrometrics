"""Data structures for the wavelength zero point of a spectrum and of a run.

A spectrum's wavelength scale is anchored on the centre of the star's
zero-order image (the undispersed image of the star). If that image is
saturated, crowded, or pulled by a neighbour, the anchor moves and every
wavelength of that spectrum shifts by the same amount. This is the zero-point
error.

`WavelengthZeroPointRecord` holds what the pipeline measured for one spectrum:
the shift, how sure it is, which method gave it, which known lines agree with
it, and whether the pipeline removed it. The fields added for the template
shift fit (#239) are private for now; they are regrouped and named for the
public interface in a later step.

`WavelengthScaleSummary` rolls the records of a whole run up into
the scatter the run-level `wavelength_scale` gate reads.
"""

from pydantic import BaseModel, ConfigDict, Field


class WavelengthZeroPointLine(BaseModel):
    """One absorption line used to measure a spectrum's zero-point offset.

    The pipeline looks for the dip a known line makes and compares where it
    found the dip with the line's known (rest) wavelength.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The line's name, for example "H-alpha".
    name: str = Field(alias="name")
    # The line's known wavelength in air, in Angstroms.
    rest_wavelength_angstrom: float = Field(alias="restWavelengthAngstrom")
    # Where the dip's centre was measured, in Angstroms.
    measured_wavelength_angstrom: float = Field(alias="measuredWavelengthAngstrom")
    # Measured minus rest, in Angstroms. Positive means the spectrum's
    # wavelengths read too high.
    offset_angstrom: float = Field(alias="offsetAngstrom")
    # The error of `offset_angstrom`, in Angstroms: the fit error and the
    # uncertainty of the line's rest position added in quadrature.
    uncertainty_angstrom: float = Field(alias="uncertaintyAngstrom")
    # The depth of the dip as a fraction of the continuum (0.1 is 10% deep).
    depth: float = Field(alias="depth")
    # How many noise widths deep the dip is. The pipeline keeps a line alone
    # only when this reaches `MINIMUM_LINE_SIGNIFICANCE`. For a hydrogen line
    # fitted together with the other hydrogen lines, it is the depth at the
    # shared shift, and the offset and its error are the shared ones.
    significance: float = Field(alias="significance")


class WavelengthZeroPointLineCheck(BaseModel):
    """Two checks of one single line against the spectrum's zero point.

    Both are measurements, recorded for the later validation. Neither one
    changes the spectrum.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The line's name, for example "Na D".
    name: str = Field(alias="name")
    # The line's known wavelength in air, in Angstroms.
    rest_wavelength_angstrom: float = Field(alias="restWavelengthAngstrom")
    # The offset this line gave by itself (measured minus rest), in Angstroms.
    offset_angstrom: float = Field(alias="offsetAngstrom")
    # The error of `offset_angstrom`, in Angstroms: the line's fit error and
    # rest uncertainty, with a measured floor for the line-to-line scatter
    # added in quadrature (see `LINE_CHECK_ERROR_FLOOR_ANGSTROM` in
    # `wavelength_zero_point.py`).
    offset_angstrom_err: float = Field(alias="offsetAngstromErr")
    # The offset predicted for this line by a fit that left the line out,
    # in Angstroms. `None` when no offset was applied or measured, or when
    # nothing else was left to fit.
    left_out_offset_angstrom: float | None = Field(default=None, alias="leftOutOffsetAngstrom")
    # `offset_angstrom` minus `left_out_offset_angstrom`, in Angstroms.
    left_out_residual_angstrom: float | None = Field(default=None, alias="leftOutResidualAngstrom")
    # How far this line sits from the straight-line fit of the single lines'
    # offsets against wavelength, in Angstroms: the stretch of the scale at
    # this line. Reported only; the scale is never changed. `None` with fewer
    # than three single lines.
    scale_residual_angstrom: float | None = Field(default=None, alias="scaleResidualAngstrom")


class WavelengthZeroPointRecord(BaseModel):
    """The zero-point offset measured for one spectrum, and what was done.

    The offset is the spectrum's own: it comes from a template shift fit
    (the spectrum slid against blurred reference spectra) when that is
    measured well, or else from the known lines. The lines are also a
    cross-check on the template fit. The pipeline shifts the spectrum's
    wavelengths by it only when `is_applied` says so.
    """

    model_config = ConfigDict(populate_by_name=True)

    # The offset, in Angstroms, before any correction: from the template
    # shift fit when `method` is "template_shift", else the weighted mean of
    # the independent lines. `None` when neither measured one.
    offset_angstrom: float | None = Field(default=None, alias="offsetAngstrom")
    # The error of `offset_angstrom`, in Angstroms. `None` with no offset.
    uncertainty_angstrom: float | None = Field(default=None, alias="uncertaintyAngstrom")
    # How many line entries were found and listed in `lines`. The hydrogen
    # lines fitted together add one entry each but are one measurement; see
    # `independent_line_count`.
    line_count: int = Field(default=0, alias="lineCount")
    # The chi-square (a sum of squared, error-scaled differences) of the
    # independent lines' offsets about their mean. `None` with fewer than two
    # lines.
    chi_square: float | None = Field(default=None, alias="chiSquare")
    # The chance of a chi-square this large if the lines truly agree. Small
    # means the lines disagree. `None` with fewer than two lines.
    agreement_p_value: float | None = Field(default=None, alias="agreementPValue")
    # `True` when the pipeline shifted this spectrum's wavelengths by
    # `offset_angstrom`. `False` when the offset was only measured.
    is_applied: bool = Field(default=False, alias="isApplied")
    # The fraction of the zero-order image that was saturated, 0 to 1.
    # `None` when it was not measured.
    zero_order_saturated_pixel_fraction: float | None = Field(
        default=None, alias="zeroOrderSaturatedPixelFraction"
    )
    # Whether that fraction reached the run's saturation flag level. `None`
    # when it was not measured.
    is_zero_order_saturated: bool | None = Field(default=None, alias="isZeroOrderSaturated")
    # The lines behind the offset, in order of rest wavelength. Hydrogen lines
    # that were fitted together all show the same offset and error.
    lines: list[WavelengthZeroPointLine] = Field(default_factory=list, alias="lines")

    # Private for now (#239 step 2); regrouped for the public interface in
    # step 3.

    # Why the template offset was not used, or why no offset was applied.
    # `None` when there is nothing to explain.
    reason: str | None = Field(default=None, alias="reason")
    # Which method set `offset_angstrom`: "template_shift" or "lines". `None`
    # when no method measured an offset.
    method: str | None = Field(default=None, alias="method")
    # How many independent measurements the lines gave: the hydrogen lines
    # fitted together count as one, each other line as one.
    independent_line_count: int = Field(default=0, alias="independentLineCount")
    # The offset of the template shift fit, in Angstroms, whether or not it
    # was used. `None` when the fit could not be made.
    template_offset_angstrom: float | None = Field(default=None, alias="templateOffsetAngstrom")
    # Its error, in Angstroms: the three terms below added in quadrature.
    template_offset_angstrom_err: float | None = Field(default=None, alias="templateOffsetAngstromErr")
    # The first term: the curvature of the chi-square curve, scaled by the
    # reduced chi-square, in Angstroms.
    template_curvature_angstrom_err: float | None = Field(default=None, alias="templateCurvatureAngstromErr")
    # The third term: the bias measured on synthetic stars when the star's own
    # reference is not in the library, in Angstroms.
    template_systematic_angstrom_err: float | None = Field(
        default=None, alias="templateSystematicAngstromErr"
    )
    # The second term: the standard deviation of the best offsets of the
    # references that fit almost as well as the best, in Angstroms.
    template_mismatch_angstrom_err: float | None = Field(default=None, alias="templateMismatchAngstromErr")
    # The reduced chi-square of the best template at the best offset.
    template_reduced_chi_square: float | None = Field(default=None, alias="templateReducedChiSquare")
    # How much the chi-square falls from the middle of the offset grid to the
    # best offset, after the reduced chi-square scaling.
    template_chi_square_drop: float | None = Field(default=None, alias="templateChiSquareDrop")
    # The fraction of the lines' signal that the best reference explains, 0
    # to 1.
    template_explained_signal_fraction: float | None = Field(
        default=None, alias="templateExplainedSignalFraction"
    )
    # `True` when the fit passed the rule for a well measured offset.
    template_is_well_measured: bool = Field(default=False, alias="templateIsWellMeasured")
    # The reference spectrum that fitted best. A nuisance parameter of the
    # fit, not the star's classification.
    template_nuisance_name: str | None = Field(default=None, alias="templateNuisanceName")
    # The weighted mean offset of the independent lines, in Angstroms,
    # whether or not it was used (the cross-check). `None` without lines.
    line_offset_angstrom: float | None = Field(default=None, alias="lineOffsetAngstrom")
    # Its error, in Angstroms.
    line_offset_angstrom_err: float | None = Field(default=None, alias="lineOffsetAngstromErr")
    # `True` when the independent lines agree with each other and number at
    # least the fewest needed to apply.
    lines_are_sufficient: bool = Field(default=False, alias="linesAreSufficient")
    # Template offset minus line offset, in Angstroms, when both exist.
    template_minus_line_offset_angstrom: float | None = Field(
        default=None, alias="templateMinusLineOffsetAngstrom"
    )
    # `False` when both measured an offset and they differ by more than the
    # allowed number of combined errors; then no offset is applied. `None`
    # when the cross-check could not be made.
    methods_agree: bool | None = Field(default=None, alias="methodsAgree")
    # The two checks of each line that was deep enough alone, in order of rest
    # wavelength.
    line_checks: list[WavelengthZeroPointLineCheck] = Field(default_factory=list, alias="lineChecks")
    # The root mean square of the left-out residuals, in Angstroms. `None`
    # with fewer than two single lines, or with no offset to predict from.
    left_out_scatter_angstrom: float | None = Field(default=None, alias="leftOutScatterAngstrom")
    # The slope of the single lines' offsets against wavelength (Angstroms of
    # offset per Angstrom of wavelength): the stretch of this spectrum's
    # scale. Reported only. `None` with fewer than three single lines.
    scale_slope: float | None = Field(default=None, alias="scaleSlope")
    # Its error.
    scale_slope_err: float | None = Field(default=None, alias="scaleSlopeErr")
    # The next five fields are filled only when `method` is "neighbors": the
    # spectrum's own offset was refused, so the offset of the other stars in
    # the same stack was used (`pre_processing.neighbor_zero_point`).
    # How many other stars of the stack gave the offset.
    neighbor_star_count: int | None = Field(default=None, alias="neighborStarCount")
    # How the neighbors' offsets were combined: "median" or "linear in y".
    neighbor_model: str | None = Field(default=None, alias="neighborModel")
    # The scatter of the neighbors' offsets about that value, in Angstroms.
    neighbor_scatter_angstrom: float | None = Field(default=None, alias="neighborScatterAngstrom")
    # The error of the stack-wide value at this star, in Angstroms (the
    # scatter turned into an error of the median or the fitted line).
    neighbor_stack_err_angstrom: float | None = Field(default=None, alias="neighborStackErrAngstrom")
    # This star's own zero-order position error, in Angstroms. It is added in
    # quadrature to the stack-wide error to give `uncertainty_angstrom`.
    zero_order_position_err_angstrom: float | None = Field(default=None, alias="zeroOrderPositionErrAngstrom")


class WavelengthScaleSummary(BaseModel):
    """How well the wavelength scale held across the spectra of a run.

    Built from the pre-processing checkpoint of each spectrum. The scatter
    numbers use only spectra whose offset was reliable enough to apply, less
    any that sit far from the rest.
    """

    model_config = ConfigDict(populate_by_name=True)

    # How many spectra the numbers below come from: those with an applied
    # offset, less the outliers named in `clipped_names`.
    spectrum_count: int = Field(alias="spectrumCount")
    # How many spectra had the offset applied, before any were clipped.
    applied_count: int = Field(alias="appliedCount")
    # The root mean square (RMS) of the offsets before any correction, in
    # Angstroms.
    rms_before_correction_angstrom: float = Field(alias="rmsBeforeCorrectionAngstrom")
    # The RMS of what is left after correction, in Angstroms: each spectrum's
    # offset error.
    rms_after_correction_angstrom: float = Field(alias="rmsAfterCorrectionAngstrom")
    # The Pearson correlation (-1 to 1) between a spectrum's absolute offset
    # and its zero-order saturated fraction. `None` when fewer than three
    # spectra have both numbers or either one does not vary.
    offset_saturation_correlation: float | None = Field(default=None, alias="offsetSaturationCorrelation")
    # How many spectra went into that correlation.
    correlation_spectrum_count: int = Field(default=0, alias="correlationSpectrumCount")
    # How many spectra had any offset measured, applied or not.
    measured_count: int = Field(default=0, alias="measuredCount")
    # The chance of offsets scattering this much about their weighted mean
    # if only their errors made them differ. Small means the stars' offsets
    # differ by more than the errors allow. `None` with fewer than two spectra.
    consistency_p_value: float | None = Field(default=None, alias="consistencyPValue")
    # The spectra with a measured offset that was not applied, so left out of
    # the numbers above.
    unapplied_names: list[str] = Field(default_factory=list, alias="unappliedNames")
    # The spectra with an applied offset that was clipped as an outlier.
    clipped_names: list[str] = Field(default_factory=list, alias="clippedNames")
