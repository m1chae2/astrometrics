"""Purpose: Test the capture of the telescope computer's settings.

Description: The capture program (``build/agent_tools/telescope_capture``)
runs over the simulator's real SSH server against made-up files, a made-up
INDI server and a made-up PHD2. The files hold made-up private values. The
tests check that none of them comes back, that only questions are sent, and
that nothing on the "telescope computer" changes.
"""

import importlib.util
import json
import socket
import sqlite3
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from simulator import telescope_ssh
from simulator.test.telescope_support import Telescope

pytestmark = pytest.mark.skipif(
    bool(telescope_ssh.missing_ssh_programs()), reason="the SSH programs are not installed"
)

FOLDER = Path(__file__).resolve().parents[2] / "build" / "agent_tools" / "telescope_capture"

#: Made-up private values; none may come back.
PRIVATE = (
    "12.3456", "-98.7654", "1234.5", "Test Town", "Test Land", "hunter2secret", "10.20.30.40",
    "obs@example.org",
    "aa:bb:cc:dd:ee:ff", "MyHomeWifi", "eyJhbGciOi", "AB12CD34SERIAL", "scope-pi.local", "77.1111", "33.2222",
    "13.8397",
)  # fmt: skip

KSTARSRC = """[Location]
CityName=Test Town
CountryName=Test Land
Latitude=12.3456
Longitude=-98.7654
Elevation=1234.5
[Ekos]
profile=Test Rig
ekosLiveUsername=obs@example.org
ekosLivePassword=hunter2secret
[Guide]
GuiderType=1
DitherPixels=1.5
PHD2Host=localhost
[Scheduler]
SchedulerPreShutdownScript=/usr/share/kstars/taskqueue/collections/observatory_shutdown.json
SchedulerNote=near Test Town at 12.34561 on 10.20.30.40
[WebServices]
Token=eyJhbGciOi.abc.def
"""

PHD2_SETTINGS = """currentProfile=1
[profile/1]
name=Rig
ExposureDurationMs=2500
[profile/1/camera]
LastMenuChoice=INDI Camera
pixelsize=3.75
[profile/1/frame]
focalLength=121
[profile/1/indi]
INDIhost=scope-pi.local
INDIport=7624
INDIcam=ZWO CCD ASI120MC-S
INDImount=Star Adventurer GTi
[profile/1/scope]
LastMenuChoice=INDI Mount
[profile/1/scope/calibration]
timestamp=Fri 02 Oct 2026
"""

INDI_ANSWER = b"""<?xml version='1.0'?>
<defNumberVector device='Star Adventurer GTi' name='GEOGRAPHIC_COORD' perm='rw' state='Ok'>
<defNumber name='LAT' min='-90' max='90'>12.3456</defNumber>
<defNumber name='LONG' min='0' max='360'>261.2346</defNumber></defNumberVector>
<defNumberVector device='Star Adventurer GTi' name='HORIZONTAL_COORD' perm='ro' state='Ok'>
<defNumber name='AZ' min='0' max='360'>77.1111</defNumber>
<defNumber name='ALT' min='-90' max='90'>33.2222</defNumber></defNumberVector>
<defNumberVector device='Star Adventurer GTi' name='EQUATORIAL_EOD_COORD' perm='rw' state='Ok'>
<defNumber name='RA' min='0' max='24'>13.8397</defNumber></defNumberVector>
<defNumberVector device='Star Adventurer GTi' name='TELESCOPE_PARK_POSITION' perm='rw' state='Ok'>
<defNumber name='PARK_RA' min='0' max='16777215'>8388608</defNumber></defNumberVector>
<defNumberVector device='ZWO CCD ASI533MM Pro' name='CCD_CONTROLS' perm='rw' state='Idle'>
<defNumber name='Gain' min='0' max='450'>0</defNumber>
<defNumber name='Offset' min='0' max='80'>10</defNumber></defNumberVector>
<defTextVector device='ZWO CCD ASI533MM Pro' name='SERIAL_NUMBER' perm='ro' state='Idle'>
<defText name='SN#'>AB12CD34SERIAL</defText></defTextVector>
"""


def _load(name: str) -> ModuleType:
    """Load one file of the capture program.

    Returns
    -------
    module : `types.ModuleType`
        The module.
    """
    sys.path.insert(0, str(FOLDER))
    try:
        specification = importlib.util.spec_from_file_location(name, FOLDER / f"{name}.py")
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(FOLDER))


class _Service:
    """A program on a port that says one thing and notes what it hears."""

    def __init__(self, greeting: bytes, answer: bytes) -> None:
        self.greeting = greeting
        self.answer = answer
        self.heard: list[bytes] = []
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        """Answer each client."""
        while True:
            try:
                client, _ = self.socket.accept()
            except OSError:
                return
            with client:
                client.settimeout(1.5)
                client.sendall(self.greeting)
                try:
                    heard = client.recv(4096)
                except OSError:
                    continue
                if heard:
                    self.heard.append(heard)
                    client.sendall(self.answer)


@pytest.fixture
def equipment() -> Iterator[tuple[_Service, _Service]]:
    """Run the made-up INDI server and PHD2.

    Yields
    ------
    indi, phd2 : `_Service`
        The two programs.
    """
    indi = _Service(b"", INDI_ANSWER)
    phd2 = _Service(
        b'{"Event":"Version","Host":"scope-pi","PHDVersion":"2.6.13"}\r\n',
        b'{"jsonrpc":"2.0","result":"Stopped","id":1}\r\n',
    )
    yield indi, phd2
    indi.socket.close()
    phd2.socket.close()


def _offers(expected: dict, left_out: str) -> str:
    """Write what the stand-in for KStars offers.

    Returns
    -------
    text : `str`
        Everything the app asks for but one method.
    """
    interfaces: dict[str, list[str]] = {}
    for _, interface, name, types in expected["methods"]:
        if name != left_out:
            arguments = "".join(f'<arg type="{kind}" direction="in"/>' for kind in types)
            interfaces.setdefault(interface, []).append(f'<method name="{name}">{arguments}</method>')
    for _, interface, name in expected["properties"]:
        interfaces.setdefault(interface, []).append(f'<property name="{name}" type="i" access="read"/>')
    parts = [f'<interface name="{name}">{"".join(items)}</interface>' for name, items in interfaces.items()]
    return "<node>" + "".join(parts) + "</node>"


def _furnish(home: Path) -> None:
    """Put the made-up settings into the home folder."""
    for folder in (".config", ".local/share/kstars", ".indi", ".phd2/darks_defects"):
        (home / folder).mkdir(parents=True)
    (home / ".config/kstarsrc").write_text(KSTARSRC, encoding="utf-8")
    (home / ".PHDGuidingV2").write_text(PHD2_SETTINGS, encoding="utf-8")
    (home / ".phd2/darks_defects/PHD2_dark_lib_1.fit").write_bytes(b"x")
    (home / ".indi/mount_config.xml").write_text(
        "<INDIDriver><newNumberVector device='GTi' name='GEOGRAPHIC_COORD'><oneNumber name='LAT'>12.3456"
        "</oneNumber></newNumberVector><newTextVector device='GTi' name='WIFI'>"
        "<oneText name='SSID'>MyHomeWifi</oneText><oneText name='CARD'>aa:bb:cc:dd:ee:ff</oneText>"
        "</newTextVector></INDIDriver>",
        encoding="utf-8",
    )
    templates = home / ".local/share/kstars/taskqueue/templates"
    templates.mkdir(parents=True)
    tasks = {
        "dome_park": ["wait_timeout"], "dome_shutter_close": ["wait_timeout"],
        "dustcap_park": ["wait_timeout"], "mount_park": ["wait_timeout"],
        "script_execute": ["script_path", "timeout"],
    }  # fmt: skip
    listed = [{"id": name, "parameters": [{"name": item} for item in items]} for name, items in tasks.items()]
    (templates / "all.json").write_text(json.dumps({"templates": listed}), encoding="utf-8")
    database = sqlite3.connect(home / ".local/share/kstars/userdb.sqlite")
    database.execute("CREATE TABLE profile (id, name, host, city, guidertype, guiderhost, guiderport)")
    database.execute(
        "INSERT INTO profile VALUES (1, 'Test Rig', '10.20.30.40', 'Test Town', 1, 'localhost', 4400)"
    )
    database.execute("CREATE TABLE opticaltrainsettings (id, opticaltrain, settings)")
    settings = json.dumps({"0": {"guideDeviation": 5, "fileDirectoryT": "/home/someone/Pictures"}})
    database.execute("INSERT INTO opticaltrainsettings VALUES (1, 1, ?)", (settings,))
    database.commit()
    database.close()


def _files(folder: Path) -> dict[str, bytes]:
    """Read every file of a folder.

    Returns
    -------
    contents : `dict` [`str`, `bytes`]
        By path.
    """
    return {str(path): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_the_capture_answers_and_keeps_private_values_there(
    telescope: Telescope, tmp_path: Path, equipment: tuple[_Service, _Service], capsys: pytest.CaptureFixture
) -> None:
    """The reports say what was asked, with nothing private and no change."""
    indi, phd2 = equipment
    capture = _load("capture")
    (tmp_path / "offers.xml").write_text(_offers(capture.expected_calls(), "removeAllJobs"), encoding="utf-8")
    _furnish(telescope.home)
    before = _files(telescope.home)
    output = tmp_path / "reports"

    ports = ["--indi-port", str(indi.port), "--phd2-port", str(phd2.port)]
    assert capture.main([telescope_ssh.host_name(), str(output), *ports]) == 0

    texts = {path.name: path.read_text(encoding="utf-8") for path in output.iterdir()}
    summary = texts["summary.txt"]
    assert "has a profile for this guide camera and mount: yes / chosen in Ekos: yes" in summary
    assert "What the app asks of KStars: 1 of " in summary
    assert "A login takes" in summary
    assert summary in capsys.readouterr().out
    assert "MISSING method /KStars/Ekos/Scheduler removeAllJobs()" in texts["method_check.txt"]
    assert texts["method_check.txt"].count("MISSING") == 1
    assert "Gain = 0  (0 to 450)" in texts["indi_properties.txt"]
    assert "Offset = 10  (0 to 80)" in texts["indi_properties.txt"]
    assert "PARK_RA = 8388608  (0 to 16777215)" in texts["indi_properties.txt"]
    assert "GEOGRAPHIC_COORD [number rw Ok ]" in texts["indi_properties.txt"]
    assert "DitherPixels" in texts["kstars_settings.json"]
    assert "guideDeviation" in texts["kstars_equipment.json"]
    assert "exposure: 2500 ms" in texts["phd2.txt"]
    assert "stored calibration: Fri 02 Oct 2026" in texts["phd2.txt"]
    assert "PHD2_dark_lib_1.fit" in texts["phd2.txt"]

    everything = "\n".join(texts.values())
    assert [value for value in PRIVATE if value.lstrip("-") in everything] == []
    assert "/home/someone" not in everything
    assert _files(telescope.home) == before
    assert indi.heard == [b"<getProperties version='1.7'/>\n"]
    assert phd2.heard
    assert all(json.loads(question)["method"].startswith("get_") for question in phd2.heard)


def test_no_program_outside_the_list_can_start() -> None:
    """The program on the telescope computer refuses anything else."""
    program = _load("on_telescope")

    for command in (("indi_setprop", "x"), ("busctl", "--user", "call"), ("sh", "-c", "true"), ("phd2",)):
        with pytest.raises(PermissionError):
            program.run(*command)


def test_a_telescope_with_nothing_on_it_is_told_plainly(telescope: Telescope, tmp_path: Path) -> None:
    """No settings, no INDI, no PHD2 server: the answers are no."""
    capture = _load("capture")
    (tmp_path / "offers.xml").write_text("<node/>", encoding="utf-8")

    assert (
        capture.main([
            telescope_ssh.host_name(),
            str(tmp_path / "out"),
            "--indi-port",
            "1",
            "--phd2-port",
            "1",
        ])
        == 0
    )

    assert "mount: no / chosen in Ekos: unknown" in (tmp_path / "out" / "summary.txt").read_text(
        encoding="utf-8"
    )
    assert "No INDI server runs" in (tmp_path / "out" / "indi_properties.txt").read_text(encoding="utf-8")


def test_the_program_runs_on_the_older_python_of_the_telescope() -> None:
    """The text sent is valid for Python 3.9, which has no newer syntax."""
    import ast

    text = _load("capture").program_text()

    ast.parse(text, feature_version=(3, 9))
    assert "except ValueError, " not in text
    assert "except OSError, " not in text
