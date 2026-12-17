"""Lockdown regression tests.

The unit tests need nothing. The integration tests drive the real endpoints
through a local LibreOffice and are skipped when soffice is not installed.
Negative control (2026-12-17, LibreOffice 26.2 without the lockdown): the
linked-image document made two requests to the listener.
"""

import http.server
import io
import os
import shutil
import subprocess
import threading
import zipfile

import pytest

import hostile_docs as h

os.environ.setdefault("MACRO_TEMPLATE_DIR", "/tmp/lo-test-macro-template")
import lockdown  # noqa: E402

HAVE_SOFFICE = shutil.which(lockdown.LIBREOFFICE_BIN) is not None
CANARY = "CANARY-7f3a9"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# --- unit: file type from bytes ---------------------------------------------

def test_real_docx_gets_word_filter():
    assert lockdown.import_filter_for(h.plain_docx("x"), ".docx") == "MS Word 2007 XML"


@pytest.mark.parametrize("ext", [".docx", ".pptx", ".ppt", ".doc", ".xlsx"])
def test_opendocument_under_office_name_is_refused(ext):
    assert lockdown.import_filter_for(h.odt_with_linked_section("/etc/hostname"), ext) is None


def test_docx_named_pptx_is_refused():
    assert lockdown.import_filter_for(h.plain_docx("x"), ".pptx") is None


def test_garbage_is_refused():
    assert lockdown.import_filter_for(b"not a document", ".doc") is None


def test_env_is_allowlisted(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "leak-me")
    env = lockdown.soffice_env(tmp_path)
    assert "SUPABASE_SECRET_KEY" not in env
    assert env["HOME"] == str(tmp_path)


def test_convert_profile_disables_macros(tmp_path):
    xcu = (lockdown.convert_profile(tmp_path) / "user" / "registrymodifications.xcu").read_text()
    assert 'oor:name="DisableMacrosExecution" oor:op="fuse"><value>true' in xcu
    assert 'oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true' in xcu


# --- integration: real LibreOffice ---------------------------------------------

pytestmark_soffice = pytest.mark.skipif(not HAVE_SOFFICE, reason="soffice not installed")


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


@pytest.fixture
def listener():
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):  # keep test output clean
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", hits
    server.shutdown()


def _pdf_text(pdf: bytes, tmp_path) -> str:
    path = tmp_path / "out.pdf"
    path.write_bytes(pdf)
    return subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True).stdout


def _docx_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("word/document.xml").decode()


def _post(client, path, name, data):
    return client.post(path, files={"file": (name, data, DOCX_MIME)})


@pytestmark_soffice
def test_plain_conversion_still_works(client, tmp_path):
    r = _post(client, "/convert", "a.docx", h.plain_docx("hello lockdown"))
    assert r.status_code == 200
    assert "hello lockdown" in _pdf_text(r.content, tmp_path)


@pytestmark_soffice
def test_linked_images_fetch_nothing(client, listener, monkeypatch):
    url, hits = listener
    monkeypatch.setenv("HOME", "/secret-home-value")
    r = _post(client, "/convert", "img.docx", h.linked_images_docx(url))
    assert r.status_code == 200
    assert hits == []


@pytestmark_soffice
def test_include_text_does_not_read_local_file(client, tmp_path):
    canary = tmp_path / "canary.txt"
    canary.write_text(CANARY)
    r = _post(client, "/convert", "inc.docx", h.include_text_docx(str(canary)))
    assert r.status_code == 200
    assert CANARY not in _pdf_text(r.content, tmp_path)


@pytestmark_soffice
@pytest.mark.parametrize("name", ["linked.ppt", "linked.docx"])
def test_disguised_opendocument_is_refused(client, tmp_path, name):
    r = _post(client, "/convert", name, h.odt_with_linked_section(str(tmp_path / "x")))
    assert r.status_code == 415


TRACKED = (
    "<w:p><w:r><w:t xml:space=\"preserve\">keep </w:t></w:r>"
    "<w:ins w:id=\"1\" w:author=\"a\" w:date=\"2026-01-01T00:00:00Z\">"
    "<w:r><w:t>INSERTED</w:t></w:r></w:ins></w:p>"
)


@pytestmark_soffice
def test_accept_tracked_changes_runs_our_macro(client):
    r = _post(client, "/tracked-changes/accept", "t.docx", h.docx(TRACKED))
    assert r.status_code == 200, r.text
    xml = _docx_xml(r.content)
    assert "INSERTED" in xml and "<w:ins " not in xml


@pytestmark_soffice
def test_reject_tracked_changes_runs_our_macro(client):
    r = _post(client, "/tracked-changes/reject", "t.docx", h.docx(TRACKED))
    assert r.status_code == 200, r.text
    assert "INSERTED" not in _docx_xml(r.content)


@pytestmark_soffice
def test_compare_produces_redlines(client):
    r = client.post("/compare", files={
        "file1": ("a.docx", h.plain_docx("the old clause"), DOCX_MIME),
        "file2": ("b.docx", h.plain_docx("the new clause"), DOCX_MIME),
    })
    assert r.status_code == 200, r.text
    xml = _docx_xml(r.content)
    assert "<w:ins " in xml or "<w:del " in xml


@pytestmark_soffice
def test_macro_profile_keeps_lockdown_after_seeding(client):
    import main
    assert lockdown.settings_applied(main._macro_template(), lockdown.APP_MACRO_SETTINGS)


@pytestmark_soffice
def test_tracked_change_endpoint_fetches_nothing(client, listener):
    url, hits = listener
    r = _post(client, "/tracked-changes/accept", "img.docx", h.linked_images_docx(url))
    assert r.status_code == 200, r.text
    assert hits == []
