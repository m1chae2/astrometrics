"""Purpose: Unit tests for reading a KStars log.

Description: The sample lines keep the form of a real KStars log: each message
the guider writes around a dither, and those of the Polar Alignment Assistant,
with its angles. All values are made up.
"""

from pathlib import Path

import pytest

from wayfindinglib.drivers.ekos.kstars_log_parser import parse_dither_events, parse_polar_alignments


def _line(time: str, message: str, module: str = "guide") -> str:
    """Build one KStars log line in the real format.

    Returns
    -------
    line : `str`
        The line, with a local time, a zone and a module name.
    """
    return f'[2026-10-02T{time} MDT INFO ][     org.kde.kstars.ekos.{module}] - "{message}"'


_LOG = "\n".join([
    _line("21:09:22.464", "Dithering by 2.5 pixels. Target: 76.4,602.5"),
    _line("21:09:23.000", "Dithering in progress. Current: 75.1,603.4"),
    _line("21:10:05.949", "Warning: Dithering failed. Autoguiding shall continue."),
    _line("21:10:05.950", "Post-dither settling for 15 seconds..."),
    _line("21:10:21.100", "Dithering completed successfully."),
    _line("21:19:39.275", "Dithering by 1.5 pixels. Target: 109.1,715.3"),
    _line("21:19:58.912", "Post-dither settling for 30 seconds..."),
    _line("21:20:28.900", "Dithering completed successfully."),
    _line("21:24:23.762", "Dithering by 2.5 pixels. Target: 108.6,714.4"),
    _line("21:24:25.000", "Dithering succeeded.", module="capture"),
])
"""Two finished dithers (one failed) and one the log ends in the middle of."""


def _write_log(tmp_path: Path, text: str) -> str:
    """Write `text` to a temporary KStars log and return its path.

    Returns
    -------
    path : `str`
        The file's path.
    """
    path = tmp_path / "log_20-23-44.txt"
    path.write_text(text)
    return str(path)


def test_each_dither_is_read_with_its_outcome_and_settle_time(tmp_path: Path) -> None:
    """A failed dither and a successful one are told apart."""
    events = parse_dither_events(_write_log(tmp_path, _LOG))

    assert [e.succeeded for e in events] == [False, True, None]
    assert [e.amplitude_px for e in events] == [2.5, 1.5, 2.5]
    assert [e.settle_s for e in events] == [15.0, 30.0, None]


def test_dither_duration_runs_from_the_start_to_the_completion_message(tmp_path: Path) -> None:
    """The first dither lasted 43 s of moving plus 15 s of settling."""
    events = parse_dither_events(_write_log(tmp_path, _LOG))

    assert events[0].duration_s == pytest.approx(58.636, abs=0.01)
    assert events[2].duration_s is None


def test_times_are_converted_from_local_time_to_utc(tmp_path: Path) -> None:
    """21:09:22 MDT is 03:09:22 UTC the next day."""
    events = parse_dither_events(_write_log(tmp_path, _LOG))

    assert events[0].timestamp == pytest.approx(1790996962.464)


def test_a_missing_file_or_a_log_without_dithers_gives_no_events(tmp_path: Path) -> None:
    """Neither case raises."""
    assert parse_dither_events(str(tmp_path / "absent.txt")) == []
    assert (
        parse_dither_events(_write_log(tmp_path, "[2026-10-02T21:09:22.464 MDT INFO ][ x] - hello\n")) == []
    )


def _align(time: str, message: str) -> str:
    """Build one line of the alignment module.

    Returns
    -------
    line : `str`
        The line, with the quotes inside the message escaped, as KStars does.
    """
    return _line(time, message.replace('"', '\\"'), module="align")


def _refresh(number: int, az: str, alt: str, total: str) -> str:
    """Build the line that Ekos writes after a picture during adjusting.

    Returns
    -------
    message : `str`
        The message.
    """
    return f'PAA Refresh({number}): Corrected az: {az}" alt: {alt}" total:  {total}"'


_START = "Starting Polar Alignment Assistant process v3.0 ..."
_STOP = "Stopping Polar Alignment Assistant process..."
_FIRST = "Polar Alignment Error:  00° 42' 28\". Azimuth: -00° 39' 33\"  Altitude: -00° 15' 29\""
_POLAR_LOG = "\n".join([
    _align("20:00:00.000", _START),
    _align("20:00:52.000", _FIRST),
    _align("20:01:00.000", _refresh(1, "-00° 03' 06", " 00° 12' 32", "00° 12' 55")),
    _align("20:03:00.000", _refresh(2, " 00° 00' 16", "-00° 00' 01", "00° 00' 16")),
    _align("20:03:10.000", _STOP),
    # A second run, ended before any refresh.
    _align("21:00:00.000", _START),
    _align("21:00:50.000", _FIRST),
    _align("21:01:00.000", _STOP),
    # A third that measured nothing.
    _align("22:00:00.000", _START),
    _align("22:00:10.000", _STOP),
])


def test_each_polar_alignment_run_gives_its_last_measurement(tmp_path: Path) -> None:
    """After the refreshes, or the first error when there were none."""
    runs = parse_polar_alignments(_write_log(tmp_path, _POLAR_LOG))

    refreshed, unrefreshed = runs
    assert refreshed == {
        "timestamp": pytest.approx(1790992800.0),
        "total_error_arcsec": 16.0,
        "az_error_arcsec": 16.0,
        "alt_error_arcsec": -1.0,
    }
    errors = (
        unrefreshed["total_error_arcsec"],
        unrefreshed["az_error_arcsec"],
        unrefreshed["alt_error_arcsec"],
    )
    assert errors == pytest.approx((2548.0, -2373.0, -929.0))


def test_a_log_cut_inside_a_run_still_gives_it(tmp_path: Path) -> None:
    """It is dated by the first line read."""
    text = _align("20:03:00.000", _refresh(9, "00° 01' 00", "00° 00' 30", "00° 01' 07"))

    (run,) = parse_polar_alignments(_write_log(tmp_path, text))

    assert run["total_error_arcsec"] == pytest.approx(67.0)
    assert parse_polar_alignments(str(tmp_path / "missing.txt")) == []
