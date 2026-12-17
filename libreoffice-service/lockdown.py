"""How LibreOffice is started on documents we did not write.

Every run gets:
  - an environment built from an allowlist, so nothing the container was
    started with (and nothing added to it later) can be expanded into a URL;
  - a user profile of its own, created for that run, whose registry blocks
    linked content, points every HTTP(S) fetch at a dead local proxy, and
    turns document macros off;
  - an import filter chosen from the file's bytes, never its name, so a file
    named report.ppt that is really an OpenDocument drawing is refused
    instead of opened with the importer that follows its links.

The tracked-changes and compare endpoints run our own Basic macros, kept in
the profile's application library. Their profile allows application macros
and nothing else: MacroSecurityLevel 3 runs no document macro.

Approach adapted from MikeOSS backend/src/lib/convert.ts (MIT).
"""

import io
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

LIBREOFFICE_BIN = os.getenv("LIBREOFFICE_BIN", "libreoffice")

SOFFICE_ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL", "TZ")

_BLOCK_LINKS_AND_NETWORK = [
    # Linked images, objects and sections from an untrusted location (every
    # location: none is trusted) are not loaded.
    ("/org.openoffice.Office.Common/Security/Scripting", "BlockUntrustedRefererLinks", "true"),
    ("/org.openoffice.Office.Common/Security/Scripting", "MacroSecurityLevel", "3"),
    # Never update links on load. Writer: 0 is never. Calc: 1 is never.
    ("/org.openoffice.Office.Writer/Content/Update", "Link", "0"),
    ("/org.openoffice.Office.Calc/Content/Update", "Link", "1"),
    # A manual proxy on the discard port: any HTTP(S) fetch fails at once.
    ("/org.openoffice.Inet/Settings", "ooInetProxyType", "2"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyPort", "9"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyPort", "9"),
    ("/org.openoffice.Inet/Settings", "ooInetNoProxy", ""),
]

CONVERT_SETTINGS = _BLOCK_LINKS_AND_NETWORK + [
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "true"),
]
# Our own application-library macros must run; MacroSecurityLevel 3 still
# refuses every macro that arrives inside a document.
APP_MACRO_SETTINGS = _BLOCK_LINKS_AND_NETWORK + [
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "false"),
]


def registry_xml(settings) -> str:
    items = "".join(
        f'<item oor:path="{path}"><prop oor:name="{name}" oor:op="fuse">'
        f"<value>{value}</value></prop></item>"
        for path, name, value in settings
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"{items}</oor:items>\n"
    )


def write_registry(profile: Path, settings) -> None:
    user = profile / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "registrymodifications.xcu").write_text(registry_xml(settings))


def soffice_env(scratch: Path) -> dict:
    env = {k: os.environ[k] for k in SOFFICE_ENV_ALLOWLIST if k in os.environ}
    env["HOME"] = str(scratch)
    env["TMPDIR"] = str(scratch)
    return env


def run_soffice(args: list, scratch: Path, profile: Path, timeout: int):
    """Run soffice with the run's own profile and the allowlisted env."""
    cmd = [
        LIBREOFFICE_BIN,
        "--headless",
        "--norestore",
        f"-env:UserInstallation={profile.absolute().as_uri()}",
        *args,
    ]
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, env=soffice_env(scratch)
    )


# --- File type from bytes --------------------------------------------------

IMPORT_FILTERS = {
    ".docx": "MS Word 2007 XML",
    ".pptx": "Impress MS PowerPoint 2007 XML",
    ".xlsx": "Calc MS Excel 2007 XML",
    ".doc": "MS Word 97",
    ".ppt": "MS PowerPoint 97",
    ".xls": "MS Excel 97",
}

_OOXML_MAIN_PART = {
    ".docx": "word/document.xml",
    ".pptx": "ppt/presentation.xml",
    ".xlsx": "xl/workbook.xml",
}

# Compound-file stream names, compared without regard to case.
_OLE2_STREAMS = {
    ".doc": ("worddocument",),
    ".ppt": ("powerpoint document",),
    ".xls": ("workbook", "book"),
}

_ZIP_SIGNATURE = b"PK\x03\x04"
_OLE2_SIGNATURE = bytes([0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1])


def _is_ooxml(data: bytes, ext: str) -> bool:
    if not data.startswith(_ZIP_SIGNATURE):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
    except zipfile.BadZipFile:
        return False
    # An OpenDocument package carries a mimetype entry; refuse it outright.
    return _OOXML_MAIN_PART[ext] in names and "mimetype" not in names


def _is_ole2(data: bytes, ext: str) -> bool:
    if not data.startswith(_OLE2_SIGNATURE):
        return False
    lowered = data.decode("utf-16-le", errors="ignore").lower()
    return any(stream in lowered for stream in _OLE2_STREAMS[ext])


def import_filter_for(data: bytes, ext: str):
    """The import filter for ext if the bytes really are that format, else None."""
    if ext in _OOXML_MAIN_PART and _is_ooxml(data, ext):
        return IMPORT_FILTERS[ext]
    if ext in _OLE2_STREAMS and _is_ole2(data, ext):
        return IMPORT_FILTERS[ext]
    return None


# --- Profiles ----------------------------------------------------------------

def convert_profile(scratch: Path) -> Path:
    profile = scratch / "profile"
    write_registry(profile, CONVERT_SETTINGS)
    return profile


def macro_profile(scratch: Path, template: Path, module_xml: str) -> Path:
    """A copy of the seeded macro template with this run's Module1.

    The registry is not rewritten here: after seeding it holds LibreOffice's
    own first-run state merged with our settings, and replacing it makes
    soffice treat the run as a first start and hang.
    """
    profile = scratch / "profile"
    shutil.copytree(template, profile)
    (profile / "user" / "basic" / "Standard" / "Module1.xba").write_text(module_xml)
    return profile


def seed_macro_template(template: Path, scratch: Path) -> None:
    """Let LibreOffice scaffold the Standard Basic library once.

    A hand-made user/basic/Standard is not registered, so the macro URL
    would resolve to nothing; --terminate_after_init builds it properly.
    """
    write_registry(template, APP_MACRO_SETTINGS)
    run_soffice(["--terminate_after_init"], scratch, template, timeout=60)
    (template / "user" / "basic" / "Standard").mkdir(parents=True, exist_ok=True)
    if not settings_applied(template, APP_MACRO_SETTINGS):
        raise RuntimeError("LibreOffice dropped the lockdown settings while seeding")


def settings_applied(profile: Path, settings) -> bool:
    """Whether the profile's registry still holds every lockdown setting."""
    xcu = (profile / "user" / "registrymodifications.xcu").read_text()
    return all(
        f'<item oor:path="{path}"><prop oor:name="{name}" oor:op="fuse"><value>{value}</value>' in xcu
        for path, name, value in settings
    )
