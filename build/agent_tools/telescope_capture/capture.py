"""Purpose: Copy a description of the real telescope computer to this one.

Description: One command, for a telescope that is switched on indoors::

    cd build/agent_tools/telescope_capture
    ../../../.venv/bin/python capture.py <host> <output folder>

It logs in once with the ``ssh`` of this computer, runs `on_telescope.py` there
from its input, and writes the reports it prints into the output folder. It
also times a few logins. It moves nothing, takes no picture and stores nothing
on the telescope computer. Private values are taken out on the telescope
computer, before anything is sent. ``--show`` prints the program that would
run there, and runs nothing.
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from expected_calls import expected_calls

#: The program that runs on the telescope computer.
PROGRAM = Path(__file__).with_name("on_telescope.py")
#: Words that name the equipment, for "has a profile for it".
GUIDE_CAMERA = ("ASI120", "ZWO ASI Camera")
MOUNT = ("Star Adventurer", "EQMod")
#: How many logins are timed.
LOGINS = 5
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=5")


def program_text(indi_port: int = 7624, phd2_port: int = 4400) -> str:
    """Build the text that runs on the telescope computer.

    Parameters
    ----------
    indi_port, phd2_port : `int`, optional
        Where INDI and PHD2 listen there. Default: their usual ports.

    Returns
    -------
    text : `str`
        `on_telescope.py`, with what the app asks of KStars written into it.
    """
    request = {
        "expected": expected_calls(),
        "guide_camera": GUIDE_CAMERA,
        "mount": MOUNT,
        "indi_port": indi_port,
        "phd2_port": phd2_port,
    }
    return PROGRAM.read_text(encoding="utf-8").replace('r"""{}"""', f'r"""{json.dumps(request)}"""')


def login_times(host: str) -> list[float]:
    """Time some logins that do nothing.

    Returns
    -------
    seconds : `list` [`float`]
        One value for each.
    """
    seconds = []
    for _ in range(LOGINS):
        started = time.perf_counter()
        command = ["ssh", *SSH_OPTIONS, "-o", "ControlPath=none", "--", host, "true"]
        subprocess.run(command, check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        seconds.append(time.perf_counter() - started)
    return seconds


def main(arguments: list[str] | None = None) -> int:
    """Run the program.

    Parameters
    ----------
    arguments : `list` [`str`], optional
        The command line. Default: ``sys.argv[1:]``.

    Returns
    -------
    status : `int`
        0 when the reports are written.
    """
    parser = argparse.ArgumentParser(description="Describe the telescope computer, read only.")
    parser.add_argument("host", nargs="?", help="its name for ssh")
    parser.add_argument("output", nargs="?", type=Path, help="a new folder for the reports")
    parser.add_argument("--show", action="store_true", help="print what would run there, and stop")
    parser.add_argument("--indi-port", type=int, default=7624, help="for a test")
    parser.add_argument("--phd2-port", type=int, default=4400, help="for a test")
    options = parser.parse_args(arguments)
    text = program_text(options.indi_port, options.phd2_port)
    if options.show:
        sys.stdout.write(text)
        return 0
    if options.host is None or options.output is None or options.host.startswith("-"):
        parser.error("give the host and the output folder")
    command = ["ssh", *SSH_OPTIONS, "--", options.host, "python3 -"]
    try:
        done = subprocess.run(command, input=text, capture_output=True, text=True, timeout=300, check=False)
        reports = json.loads(done.stdout) if done.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError) as error:
        sys.stderr.write(f"The telescope computer gave no usable answer: {type(error).__name__}\n")
        return 1
    if reports is None:
        sys.stderr.write(f"It did not work: {done.stderr.strip()[-2000:]}\n")
        return 1
    seconds = login_times(options.host)
    reports["summary.txt"] += (
        f"A login takes {1000 * statistics.median(seconds):.0f} ms (middle of {LOGINS}; "
        f"{1000 * min(seconds):.0f} to {1000 * max(seconds):.0f})\n"
    )
    options.output.mkdir(parents=True, exist_ok=False)
    for name, content in reports.items():
        # The names come from another computer: keep only the last part.
        (options.output / Path(name).name).write_text(content, encoding="utf-8")
    sys.stdout.write(f"{reports['summary.txt']}\nThe reports are in {options.output}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
