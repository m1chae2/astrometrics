"""Purpose: Values of the real telescope that the app does not store.

Description: The fit (`simulator.fit`) works out most settings of the
simulators from the stored nights. The values here are not stored there. They
were read from the real telescope computer (KStars 3.8.3) on 25 December 2026
with ``build/agent_tools/telescope_capture``, except where a line names
another source. Change a value only from a newer record.

`EKOS_OPTIONS` holds the options of Ekos that change how a night goes. Each
start writes them into its KStars (`simulator.ekos_options`).
"""

__all__ = [
    "EKOS_OPTIONS",
    "EMPTY_SLOT_NAME",
    "FILTER_WHEEL_NAMES",
    "FOCUSER_BACKLASH_STEPS",
    "GUIDE_EXPOSURE_MS",
    "PANEL_EXPOSURE_S",
    "PANEL_FILTER_SHARE",
    "PANEL_LEVEL_ADU",
    "POLAR_ERROR_ARCSEC",
    "POLAR_ERROR_DATE",
]

#: The names of the real wheel's filters, in the order of their slots, with
#: the short name the app uses.
FILTER_WHEEL_NAMES = (("Spectroscopy", "SPEC"), ("Luminance", "L"))
#: What the wheel calls each empty slot. The real wheel has 5 slots and says
#: this of the last three. The INDI simulator has 8, which cannot change.
EMPTY_SLOT_NAME = "None"
#: The light that the flats are taken against, from the flats of the library
#: (ASI533MM Pro on the Apertura 75Q, 3 October 2026, gain 0): their median
#: level through the Luminance filter at this exposure, and how much of it
#: each other filter of the wheel lets through.
PANEL_LEVEL_ADU = 29600
PANEL_EXPOSURE_S = 0.55
PANEL_FILTER_SHARE = {"Luminance": 1.0, "Spectroscopy": 0.87}
#: The focuser's backlash setting.
FOCUSER_BACKLASH_STEPS = 244
#: The guide camera's exposure. The logs agree: a guide picture took 2.63 s
#: from its start to its arrival (median of 11017). Its gain is 50, which the
#: guide camera simulator has by itself.
GUIDE_EXPOSURE_MS = 2000
#: The polar error left after the alignment of 3 October 2026, the only one on
#: record. It was 34 arcmin before the mount was adjusted.
POLAR_ERROR_ARCSEC = 6.0
POLAR_ERROR_DATE = "2026-10-03"

#: Options with the names KStars uses. ``Capture``, ``Focus``, ``Mount`` and
#: ``Align`` are also kept for each optical train, some under other names; the
#: groups of the settings file (``kstarsrc``) are under ``file``. The guider's
#: own numbers are left out: the real telescope uses KStars's guider, and the
#: simulator uses PHD2.
EKOS_OPTIONS = {
    "Capture": {
        "enforceGuideDeviation": True,
        "guideDeviation": 5,
        "guideDeviationReps": 3,
        "enforceStartGuiderDrift": True,
        "startGuideDeviation": 5,
        "enforceAutofocusOnTemperature": True,
        "maxFocusTemperatureDelta": 1,
        "enforceRefocusEveryN": True,
        "refocusEveryN": 60,
        "refocusAfterMeridianFlip": False,
        "cameraTemperatureN": -10,
    },
    "Focus": {
        "focusAlgorithm": "Linear 1 Pass",
        "focusCurveFit": "Hyperbola",
        "focusDetection": "SEP",
        "focusSEPProfile": "1-Focus-Default-Donut",
        "focusDonut": True,
        "focusRefineCurveFit": True,
        "focusFilter": "Luminance",
        "focusExposure": 1,
        "focusGain": 0,
        "focusTicks": 20,
        "focusOutSteps": 5,
        "focusNumSteps": 11,
        "focusAFOverscan": 100,
        "focusBacklash": 244,
        "focusSettleTime": 1,
        "focusSuspendGuiding": False,
        "focusGuideSettleTime": 0,
        "focusBoxSize": 32,
        "focusFullFieldOuterRadius": 80,
        "focusCaptureTimeout": 30,
        "focusMotionTimeout": 30,
    },
    "Mount": {
        "executeMeridianFlip": True,
        "meridianFlipOffsetDegrees": 10,
    },
    "Align": {
        "alignExposure": 1,
        "alignFilter": "Luminance",
        "alignGain": 0,
        "alignAccuracyThreshold": 60,
        "alignSettlingTime": 5000,
        "alignUseCurrentFilter": False,
    },
    "file": {
        "Align": {
            "AlignExposure": 1,
            "AlignFilter": "Luminance",
            "AlignAccuracyThreshold": 60,
            "AlignSettlingTime": 5000,
        },
        "Guide": {"DitherEnabled": True, "DitherPixels": 1.5, "DitherSettle": 30, "DitherFrames": 5},
        "Mount": {"ExecuteMeridianFlip": True, "MeridianFlipOffsetDegrees": 10},
    },
}
