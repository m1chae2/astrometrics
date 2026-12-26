"""Purpose: Describe the telescope computer without changing anything on it.

Description: `capture.py` sends this program to the telescope computer, where
``python3 -`` runs it from its input. Nothing is stored there. It needs only
Python 3.9 and prints one JSON text: the reports, by file name.

It only looks. It reads files, asks the package list, asks KStars what it
offers (without opening it), and asks an INDI server and a PHD2 that already
run for their state. The only programs it may start are in `ALLOWED`. It
connects no device, moves nothing and takes no picture.

Everything private is taken out here, before the result leaves the computer.
See `Cleaner`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Any

#: The programs this script may start, each with the words that must follow.
ALLOWED = (
    ("dpkg-query", "-W"),
    ("uname", "-srm"),
    ("busctl", "--user", "--auto-start=no", "--timeout=10", "--json=short", "call"),
)
REMOVED = "[removed]"
#: The packages whose versions are listed.
PACKAGES = re.compile(
    r"kstars|indi|phd2|stellarsolver|astrometry|stellarmate|ekos|libasi|gsc|siril|rsync|openssh"
)
#: Names whose value says where or who, whatever file they are in.
PRIVATE_NAMES = re.compile(
    r"(^|_)lat($|_)|latitude|(^|_)long?($|_)|longitude|elev|geographic|location|(^|_)site|city_?name|(^|_)city|"
    r"province|country|timezone|observer|time_utc|(^|_)lst($|_)|sidereal|horizontal|^alt$|^az$|park_alt|park_az|"
    r"pass(word|phrase)|passwd|secret|token|credential|api_?key|(^|_)auth|license|serial|(^|_)user|username|e-?mail|"
    r"ssid|(^|_)psk|wifi|wlan|network|host|address|(^|_)ip($|_)|(^|_)mac($|_)|url|uuid|"
    r"device_port|port_scan|system_ports|"
    # With the time, where a parked mount points tells where it stands.
    r"equatorial|target_eod|mount_axes|^align(point|telescope)|standardsyncpoint",
    re.IGNORECASE,
)
#: The groups of KStars's settings that say how a night goes. Others, such as
#: ``Location``, are not copied at all.
KSTARS_GROUPS = (
    "Align", "Analyze", "Calibration", "Capture", "DarkLibrary", "Ekos", "Focus", "Guide", "indi",
    "Mount", "Observatory", "Polar", "Scheduler", "StellarSolver",
)  # fmt: skip
#: The tables and columns of KStars's database that are copied.
KSTARS_TABLES = {
    "profile": ("id", "name", "host", "port", "autoconnect", "guidertype", "guiderhost", "guiderport",
                "indihub", "portselector", "driversource", "scripts"),
    "driver": ("id", "label", "role", "profile"),
    "customdrivers": ("id", "Name", "Label", "Manufacturer", "Family", "Exec", "Version"),
    "opticaltrains": ("id", "profile", "name", "mount", "dustcap", "lightbox", "scope", "reducer", "rotator",
                      "focuser", "filterwheel", "camera", "guider"),
    "opticaltrainsettings": ("id", "opticaltrain", "settings"),
    "profilesettings": ("id", "profile", "settings"),
    "telescope": ("id", "Vendor", "Aperture", "Model", "Type", "FocalLength"),
    "filter": ("id", "Vendor", "Model", "Type", "Color", "Exposure", "Offset", "UseAutoFocus", "LockedFilter",
               "AbsoluteFocusPosition", "FocusTicksPerTemp", "FocusTicksPerAlt", "Wavelength"),
}  # fmt: skip
GUIDER_NAMES = {0: "KStars's own guider", 1: "PHD2", 2: "LinGuider"}
#: What PHD2 is asked. Every one only reads.
PHD2_QUESTIONS = (
    "get_app_state", "get_connected", "get_current_equipment", "get_profile", "get_profiles", "get_exposure",
    "get_pixel_scale", "get_calibrated", "get_dec_guide_mode", "get_search_region",
)  # fmt: skip


class Cleaner:
    """Takes private values out of every text.

    A value under a private name is replaced and also remembered, so that the
    same text is removed wherever else it stands. Addresses, network cards,
    e-mail addresses, login tokens and the name of this computer are removed
    by their shape.
    """

    PATTERNS = (
        re.compile(r"\beyJ[\w-]{5,}(\.[\w-]+)*"),
        re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
        re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.IGNORECASE),
        re.compile(r"\b(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}\b"),
        re.compile(r"\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{0,4}\b|\bfe80:[0-9a-f:]+", re.IGNORECASE),
        re.compile(r"\b[\w-]+\.local\b"),
        # Degrees, minutes and seconds, as positions are often written.
        re.compile(r"-?\d{1,3}\s*[°:]\s*\d{1,2}\s*['′:]\s*\d{1,2}(\.\d+)?\s*[\"″]?\s*[NSEW]\b"),
    )

    def __init__(self) -> None:
        """Start with the names of this computer and its user."""
        self.known = set()
        for name in (socket.gethostname(), socket.getfqdn()):
            self.remember(name)

    def remember(self, value: object) -> None:
        """Keep a private value, to remove it everywhere."""
        text = str(value).strip().strip("\"'")
        if (
            len(text) < 4
            or text.startswith("/")
            or text.lower() in ("true", "false", "none", "null", "localhost", "127.0.0.1")
        ):
            return
        if re.fullmatch(r"-?\d+(\.0*)?", text):
            return  # a plain whole number is not telling, and stands everywhere
        self.known.add(text)
        number = re.fullmatch(r"-?(\d+\.\d\d)\d*", text)
        if number:
            # The same position with more or fewer decimals.
            self.known.add(number.group(1))

    def private(self, name: str) -> bool:
        """Say whether a name's value must go.

        Returns
        -------
        is_private : `bool`
            `True` to remove it.
        """
        return bool(PRIVATE_NAMES.search(name))

    def field(self, name: str, value: Any) -> Any:
        """Give a value, or the mark in its place when its name is private.

        Returns
        -------
        value : `object`
            What may be shown.
        """
        if str(value).lower() in ("none", "", "on", "off", "true", "false") or not self.private(name):
            return value
        if "host" in name.lower() and str(value).lower() in ("localhost", "127.0.0.1"):
            return "this computer"
        self.remember(value)
        return REMOVED

    def tree(self, value: Any, name: str = "") -> Any:
        """Clean values inside lists and dictionaries.

        Returns
        -------
        value : `object`
            The same shape, cleaned.
        """
        if isinstance(value, dict):
            return {key: self.tree(item, str(key)) for key, item in value.items()}
        if isinstance(value, list):
            return [self.tree(item, name) for item in value]
        return self.field(name, value)

    def text(self, text: str) -> str:
        """Remove every known value and every private shape.

        Returns
        -------
        text : `str`
            The text that may leave the computer.
        """
        for value in sorted(self.known, key=len, reverse=True):
            text = re.sub(rf"(?<![\w.]){re.escape(value)}\d*", REMOVED, text)
        for pattern in self.PATTERNS:
            text = pattern.sub(REMOVED, text)
        return re.sub(r"/home/[^/\s\"']+", "/home/user", text)


def run(*command: str) -> tuple[int, str]:
    """Run one of the allowed programs.

    Returns
    -------
    status, output : `int`, `str`
        127 when it is not installed.

    Raises
    ------
    PermissionError
        If the program is not on the list.
    """
    if not any(command[: len(start)] == start for start in ALLOWED):
        raise PermissionError(f"not allowed: {command[0]}")
    try:
        done = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            timeout=30, check=False,
        )  # fmt: skip
    except FileNotFoundError:
        return 127, f"{command[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, f"{command[0]} gave no answer"
    return done.returncode, done.stdout.decode("utf-8", "replace")


def packages() -> dict[str, str]:
    """List the versions of the astronomy packages.

    Returns
    -------
    versions : `dict` [`str`, `str`]
        By package name.
    """
    status, output = run("dpkg-query", "-W", "-f", "${Package}\t${Version}\t${db:Status-Abbrev}\n")
    found = {}
    if status == 0:
        for line in output.splitlines():
            name, version, state = [*line.split("\t"), "", ""][:3]
            if state.startswith("ii") and re.search(
                r"kstars|indi|phd2|stellarsolver|astrometry|stellarmate|ekos|libasi|gsc|siril|rsync|openssh",
                name,
            ):
                found[name] = version
    return found


def bus_call(*words: str) -> tuple[list | None, str]:
    """Ask on the desktop bus. It never starts a program.

    Returns
    -------
    values, error : `list` or `None`, `str`
        The answer, or why there is none.
    """
    status, output = run(*ALLOWED[2], "--", *words)
    if status != 0:
        return None, output.strip()
    try:
        return json.loads(output)["data"], ""
    except (ValueError, KeyError):
        return None, output.strip()


def offered(path: str) -> tuple[dict | None, dict | None]:
    """Read what KStars offers at one place.

    Returns
    -------
    methods, properties : `dict`, `dict`
        By ``(interface, name)``: the argument types of each form of a
        method, and the type of a property. `None` for both without KStars.
    """
    words = ("org.kde.kstars", path, "org.freedesktop.DBus.Introspectable", "Introspect")
    answer, _ = bus_call(*words)
    if not answer:
        return None, None
    methods, properties = {}, {}
    for interface in ElementTree.fromstring(answer[0]).iter("interface"):
        for method in interface.iter("method"):
            types = "".join(
                argument.get("type", "")
                for argument in method.iter("arg")
                if argument.get("direction", "in") == "in"
            )
            methods.setdefault((interface.get("name"), method.get("name")), []).append(types)
        for item in interface.iter("property"):
            properties[interface.get("name"), item.get("name")] = item.get("type")
    return methods, properties


def task_templates() -> tuple[dict[str, list], list[str]]:
    """Read the tasks that the closing queue of KStars knows.

    Returns
    -------
    tasks : `dict` [`str`, `list`]
        The parameters of each task, by its name.
    folders : `list` [`str`]
        Where they were found.
    """
    tasks, folders = {}, []
    for base in ("/usr/share", "/usr/local/share", str(Path.home() / ".local/share")):
        folder = Path(base) / "kstars" / "taskqueue"
        if not folder.is_dir():
            continue
        folders.append(str(folder))
        for path in sorted(folder.rglob("*.json")):
            try:
                content = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for template in content.get("templates", []) if isinstance(content, dict) else []:
                names = [parameter.get("name") for parameter in template.get("parameters", [])]
                tasks[template.get("id")] = names
    return tasks, folders


def check_kstars(expected: dict[str, list]) -> tuple[list[str], str]:
    """Compare what the app asks for with what this KStars offers.

    Returns
    -------
    lines, verdict : `list` [`str`], `str`
        One line for each question, and the short result.
    """
    lines, missing, asked = [], 0, 0
    names, error = bus_call(
        "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames"
    )
    is_open = bool(names) and "org.kde.kstars" in names[0]
    if is_open:
        places = {}
        for kind, entries in (("method", expected["methods"]), ("property", expected["properties"])):
            for entry in entries:
                path, interface, name = entry[:3]
                if path not in places:
                    places[path] = offered(path)
                table = places[path][0 if kind == "method" else 1] or {}
                found = table.get((interface, name))
                good = found is not None and (kind == "property" or entry[3] in found)
                asked, missing = asked + 1, missing + (not good)
                note = "" if good else f"  offered: {found}"
                wanted = f"({entry[3]})" if kind == "method" else ""
                lines.append(f"{'ok     ' if good else 'MISSING'} {kind} {path} {name}{wanted}{note}")
        for name in expected["options"]:
            value, error = bus_call("org.kde.kstars", "/KStars", "org.kde.kstars", "getOption", "s", name)
            good = value is not None
            asked, missing = asked + 1, missing + (not good)
            lines.append(f"{'ok     ' if good else 'MISSING'} option {name}{'' if good else '  ' + error}")
    else:
        lines.append(f"KStars is not open, so its methods could not be checked. {error}")
    tasks, folders = task_templates()
    for name, parameters in expected["tasks"]:
        good = name in tasks and set(parameters) <= set(tasks[name])
        asked, missing = asked + 1, missing + (not good)
        note = "" if good else f"  offered: {tasks.get(name)}"
        lines.append(f"{'ok     ' if good else 'MISSING'} task {name} {parameters}{note}")
    lines.append(f"Task folders: {', '.join(folders) or 'none'}")
    verdict = f"{missing} of {asked} missing" if missing else f"all {asked} are there"
    if not is_open:
        verdict = f"methods NOT CHECKED (open KStars and run this again); tasks: {verdict}"
    return lines, verdict


def kstars_settings(cleaner: Cleaner) -> dict[str, dict]:
    """Read the settings that say how a night goes.

    Returns
    -------
    groups : `dict` [`str`, `dict`]
        By group; only those of `KSTARS_GROUPS`.
    """
    path, groups, group = Path.home() / ".config" / "kstarsrc", {}, None
    if not path.is_file():
        return groups
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        header = re.fullmatch(r"\[(.*)\]", line.strip())
        if header:
            group = header.group(1)
        elif "=" in line and group is not None:
            name, value = line.split("=", 1)
            shown = cleaner.field(name, value)
            if group == "Location":
                cleaner.remember(value)
            elif group in KSTARS_GROUPS and "Geometry" not in name:
                groups.setdefault(group, {})[name] = shown
    return groups


def kstars_database(cleaner: Cleaner) -> dict[str, list]:
    """Read the equipment tables of KStars, read only.

    Returns
    -------
    tables : `dict` [`str`, `list`]
        The rows of each table of `KSTARS_TABLES`.
    """
    path, tables = Path.home() / ".local/share/kstars/userdb.sqlite", {}
    if not path.is_file():
        return tables
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        for table, columns in KSTARS_TABLES.items():
            present = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
            kept = [column for column in columns if column in present]
            if not kept:
                continue
            quoted = ", ".join(f'"{column}"' for column in kept)
            rows = []
            for row in connection.execute(f'SELECT {quoted} FROM "{table}"'):
                values = dict(zip(kept, row))
                if isinstance(values.get("settings"), (str, bytes)):
                    try:
                        values["settings"] = json.loads(values["settings"])
                    except ValueError:
                        values["settings"] = "not readable"
                rows.append(cleaner.tree(values))
            tables[table] = rows
    except sqlite3.Error as error:
        tables["error"] = [str(error)]
    finally:
        connection.close()
    return tables


def chosen_guider(settings: dict[str, dict], tables: dict[str, list]) -> tuple[int | None, str]:
    """Say which guider the Ekos profile in use names.

    Returns
    -------
    guider, sentence : `int` or `None`, `str`
        KStars's number for it, and the words.
    """
    name = settings.get("Ekos", {}).get("profile")
    profiles = tables.get("profile", [])
    row = next((entry for entry in profiles if entry.get("name") == name), None)
    if row is None and len(profiles) == 1:
        row = profiles[0]
    if row is None:
        return None, "the profile in use could not be told"
    number = row.get("guidertype")
    sentence = f"profile '{row.get('name')}' uses {GUIDER_NAMES.get(number, 'an unknown guider')}"
    if number == 1:
        sentence += f" at {row.get('guiderhost') or 'this computer'}, port {row.get('guiderport')}"
    return number, sentence


def read_port(
    port: int, question: bytes = b"", quiet_seconds: float = 3.0, limit_seconds: float = 30.0
) -> bytes | None:
    """Send one text to a program on this computer and collect the answer.

    Returns
    -------
    answer : `bytes` or `None`
        `None` when nothing listens there.
    """
    try:
        connection = socket.create_connection(("127.0.0.1", port), timeout=3)
    except OSError:
        return None
    received = []
    with connection:
        connection.settimeout(quiet_seconds)
        try:
            if question:
                connection.sendall(question)
            end = time.monotonic() + limit_seconds
            while time.monotonic() < end:
                piece = connection.recv(65536)
                if not piece:
                    break
                received.append(piece)
        except OSError:
            pass  # silence ends the answer
    return b"".join(received)


def indi_devices(cleaner: Cleaner, port: int) -> str:
    """Ask an INDI server that already runs for its devices' properties.

    The one message sent asks for the definitions. It changes nothing.

    Returns
    -------
    text : `str`
        One line for each element, with its limits.
    """
    answer = read_port(port, b"<getProperties version='1.7'/>\n")
    if answer is None:
        return "No INDI server runs. Connect the equipment in Ekos and run this again.\n"
    parser, reports = ElementTree.XMLPullParser(["end"]), {}
    parser.feed(b"<all>" + re.sub(rb"<\?xml[^>]*\?>", b"", answer))
    try:
        elements = [event[1] for event in parser.read_events()]
    except ElementTree.ParseError as error:
        return f"The answer of the INDI server could not be read: {error}\n"
    for vector in elements:
        if not (vector.tag.startswith("def") and vector.tag.endswith("Vector")):
            continue
        name = vector.get("name", "")
        # A server tells some properties twice; the last one counts.
        lines = reports[vector.get("device"), name] = []
        lines.append(
            f"{vector.get('device')}.{name} [{vector.tag[3:-6].lower()} {vector.get('perm')} "
            f"{vector.get('state')} {vector.get('rule') or ''}]"
        )
        # A port, a position or a sky direction is private as a whole.
        whole = cleaner.private(name)
        for item in vector:
            value = (item.text or "").strip()
            if whole and value not in ("", "0", "Off", "On"):
                cleaner.remember(value)
                value = REMOVED
            limits = f"  ({item.get('min')} to {item.get('max')})" if item.get("max") else ""
            lines.append(f"    {item.get('name')} = {cleaner.field(item.get('name', ''), value)}{limits}")
    return "\n".join(line for lines in reports.values() for line in lines) + "\n"


def indi_files(cleaner: Cleaner) -> str:
    """Read the drivers' saved settings.

    Returns
    -------
    text : `str`
        The property values of each file.
    """
    lines = []
    for path in sorted((Path.home() / ".indi").glob("*.xml")):
        lines.append(f"== {path.name}")
        try:
            root = ElementTree.fromstring(re.sub(r"<\?xml[^>]*\?>", "", path.read_text("utf-8", "replace")))
        except (OSError, ElementTree.ParseError) as error:
            lines.append(f"not readable: {error}")
            continue
        for vector in root.iter():
            name = vector.get("name") or vector.tag
            for item in vector:
                if len(item) or not item.get("name"):
                    continue
                value = (item.text or "").strip()
                if cleaner.private(name) and value not in ("", "0", "On", "Off"):
                    cleaner.remember(value)
                    value = REMOVED
                lines.append(f"{name}.{item.get('name')} = {cleaner.field(item.get('name'), value)}")
    return "\n".join(lines or ["No saved driver settings."]) + "\n"


def phd2_profiles(cleaner: Cleaner) -> dict[str, dict]:
    """Read PHD2's settings files.

    Returns
    -------
    files : `dict` [`str`, `dict`]
        By file name, the values of each section.
    """
    files = {}
    for path in sorted(Path.home().glob(".PHDGuidingV2*")):
        sections, section = {}, ""
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            header = re.fullmatch(r"\[(.*)\]", line.strip())
            if header:
                section = header.group(1)
            elif "=" in line:
                name, value = line.split("=", 1)
                sections.setdefault(section, {})[name] = cleaner.field(name, value)
        files[path.name] = sections
    return files


def phd2_report(
    cleaner: Cleaner, versions: dict[str, str], request: dict[str, Any]
) -> tuple[list[str], dict[str, bool]]:
    """Find out whether PHD2 is there, set up, and running.

    Returns
    -------
    lines, summary : `list` [`str`], `dict`
        The report, and the answers for the top of the output.
    """
    port = request["phd2_port"]
    package = next(
        (f"{name} {version}" for name, version in versions.items() if name.startswith("phd2")), None
    )
    program = shutil.which("phd2") or next(
        (path for path in ("/usr/bin/phd2", "/usr/local/bin/phd2") if os.path.exists(path)), None
    )
    running = False
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        try:
            running = running or (
                entry.isdigit() and Path("/proc", entry, "comm").read_text().strip().startswith("phd2")
            )
        except OSError:
            continue
    lines = [
        f"Installed: {'yes' if package or program else 'no'} ({package or program or 'nothing found'})",
        f"Running now: {'yes' if running else 'no'}",
    ]
    greeting = read_port(port, quiet_seconds=1.0, limit_seconds=2.0)
    lines.append(f"Its server answers on port {port}: {'no' if greeting is None else 'yes'}")
    if greeting is not None:
        first = greeting.decode("utf-8", "replace").splitlines()[:1]
        lines += [
            f"    {json.dumps(cleaner.tree(json.loads(line)))}" for line in first if line.startswith("{")
        ]
        for question in PHD2_QUESTIONS:
            asked = json.dumps({"method": question, "id": 1}).encode() + b"\r\n"
            answer = read_port(port, asked, quiet_seconds=1.5, limit_seconds=3.0) or b""
            for line in answer.decode("utf-8", "replace").splitlines():
                if '"jsonrpc"' in line:
                    reply = cleaner.tree(json.loads(line))
                    lines.append(f"    {question}: {json.dumps(reply.get('result', reply.get('error')))}")

    fits = []
    for file_name, sections in phd2_profiles(cleaner).items():
        lines.append(f"Settings file {file_name}")
        current = sections.get("", {}).get("currentProfile")
        for section, values in sections.items():
            number = re.fullmatch(r"profile/(\d+)", section)
            if not number:
                continue
            inner = {
                name[len(section) + 1 :]: part
                for name, part in sections.items()
                if name.startswith(section + "/")
            }
            indi = inner.get("indi", {})
            camera_choice = inner.get("camera", {}).get("LastMenuChoice", "none")
            mount_choice = inner.get("scope", {}).get("LastMenuChoice", "none")
            camera_text = f"{camera_choice} {indi.get('INDIcam', '')}".strip()
            mount_text = f"{mount_choice} {indi.get('INDImount', '')}".strip()
            good = _names(request["guide_camera"], camera_text) and _names(request["mount"], mount_text)
            fits.append(good)
            calibration = inner.get("scope/calibration", {})
            name = values.get("name") or sections.get("profile", {}).get(f"{number.group(1)}/name", "unnamed")
            exposure = values.get("ExposureDurationMs") or inner.get("frame", {}).get("ExposureDurationMs")
            lines += [
                f"    Profile {number.group(1)} '{name}'{' (in use)' if number.group(1) == current else ''}",
                f"        guide camera: {camera_text}; mount: {mount_text}; fits the equipment: "
                f"{'yes' if good else 'no'}",
                f"        INDI server: {indi.get('INDIhost', 'not set')}, "
                f"port {indi.get('INDIport', 'not set')}",
                f"        focal length: {inner.get('frame', {}).get('focalLength', 'not set')} mm; "
                f"exposure: {exposure or 'not set'} ms; pixel size: "
                f"{inner.get('camera', {}).get('pixelsize', 'not set')}",
                f"        stored calibration: {calibration.get('timestamp', 'none')}",
            ]
    if not fits:
        lines.append("No PHD2 profile was found.")
    dark_folder = Path.home() / ".phd2" / "darks_defects"
    darks = sorted(path.name for path in dark_folder.glob("*")) if dark_folder.is_dir() else []
    lines.append(f"Dark library and defect maps: {', '.join(darks) or 'none'}")
    return lines, {"installed": bool(package or program), "profile": any(fits)}


def _names(wanted: list[str], text: str) -> bool:
    """Say whether a text names one of the wanted devices.

    Returns
    -------
    named : `bool`
        `True` when one of the words is in it.
    """
    return any(word.lower() in text.lower() for word in wanted)


def main(request: dict[str, Any]) -> dict[str, str]:
    """Collect every report and clean it.

    Returns
    -------
    reports : `dict` [`str`, `str`]
        The text of each file, by its name.
    """
    cleaner = Cleaner()
    versions = packages()
    # The settings first: they hold the private values to look for elsewhere.
    settings = kstars_settings(cleaner)
    tables = kstars_database(cleaner)
    reports = {
        "indi_properties.txt": indi_devices(cleaner, request["indi_port"]),
        "indi_saved_settings.txt": indi_files(cleaner),
        "kstars_settings.json": json.dumps(settings, indent=1, sort_keys=True),
        "kstars_equipment.json": json.dumps(tables, indent=1),
    }
    phd2_lines, phd2 = phd2_report(cleaner, versions, request)
    guider, sentence = chosen_guider(settings, tables)
    phd2_lines.append(f"Ekos: {sentence}")
    reports["phd2.txt"] = "\n".join(phd2_lines) + "\n"
    check_lines, verdict = check_kstars(request["expected"])
    reports["method_check.txt"] = "\n".join(check_lines) + "\n"

    release = Path("/etc/os-release")
    system = re.search(r'PRETTY_NAME="?([^"\n]*)', release.read_text()) if release.is_file() else None
    bus = Path(f"/run/user/{os.getuid()}/bus")
    tools = {name: shutil.which(name) or "missing" for name in ("busctl", "rsync", "base64", "python3", "sh")}
    reports["system.txt"] = "\n".join([
        f"System: {system.group(1) if system else 'unknown'}; {run('uname', '-srm')[1].strip()}",
        f"Python: {sys.version.split()[0]}",
        f"Desktop bus of the user: {'there' if bus.exists() else 'NOT THERE'}",
        *(f"{name}: {place}" for name, place in tools.items()),
        "",
        *(f"{name} {version}" for name, version in sorted(versions.items())),
        "",
    ])

    def said(value: object) -> str:
        """Give yes or no.

        Returns
        -------
        word : `str`
            The word.
        """
        return "yes" if value else "no"

    version = next((versions[name] for name in ("kstars-bleeding", "kstars") if name in versions), None)
    reports["summary.txt"] = "\n".join([
        f"PHD2: installed: {said(phd2['installed'])} / has a profile for this guide camera and mount: "
        f"{said(phd2['profile'])} / chosen in Ekos: {'unknown' if guider is None else said(guider == 1)}",
        f"Ekos: {sentence}",
        f"KStars: {version or 'no package found'}",
        f"What the app asks of KStars: {verdict}",
        "",
    ])
    return {name: cleaner.text(text) for name, text in reports.items()}


if __name__ == "__main__":
    # `capture.py` writes what the app needs in place of the empty text.
    sys.stdout.write(json.dumps(main(json.loads(r"""{}"""))))
