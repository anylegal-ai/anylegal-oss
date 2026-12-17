"""Builders for hostile documents used by the lockdown tests.

Each builder returns raw bytes. Nothing here touches the network; the tests
point the documents at a local listener and a local canary file and check
that LibreOffice fetched or rendered neither.
"""

import io
import zipfile

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

W_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
)

IMAGE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"


def _linked_picture(rel_id: str, n: int) -> str:
    return f"""<w:p><w:r><w:drawing><wp:inline><wp:extent cx="952500" cy="952500"/>
<wp:docPr id="{n}" name="p{n}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="p{n}"/><pic:cNvPicPr/></pic:nvPicPr>
<pic:blipFill><a:blip r:link="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="952500" cy="952500"/></a:xfrm><a:prstGeom prst="rect"/></pic:spPr>
</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"""


def _zip(parts: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return buf.getvalue()


def docx(body_xml: str, rels: list[tuple[str, str, str]] = ()) -> bytes:
    """A minimal DOCX. rels: (id, type, external target)."""
    rel_xml = "".join(
        f'<Relationship Id="{i}" Type="{t}" Target="{target}" TargetMode="External"/>'
        for i, t, target in rels
    )
    return _zip({
        "[Content_Types].xml": CONTENT_TYPES,
        "_rels/.rels": ROOT_RELS,
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                             f'<w:document {W_NS}><w:body>{body_xml}</w:body></w:document>',
        "word/_rels/document.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{rel_xml}</Relationships>",
    })


def plain_docx(text: str) -> bytes:
    return docx(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>")


def linked_images_docx(listener: str) -> bytes:
    """External images: a plain URL, and the CVE-2026-63278 shape that
    expands an environment variable into the URL."""
    targets = [
        f"{listener}/plain.png",
        f"vnd.sun.star.expand:{listener}/expand/$HOME.png",
    ]
    rels = [(f"rId{i + 10}", IMAGE_REL, t) for i, t in enumerate(targets)]
    body = "".join(_linked_picture(r[0], i + 1) for i, r in enumerate(rels))
    return docx(body + "<w:p><w:r><w:t>images</w:t></w:r></w:p>", rels)


def include_text_docx(canary_path: str) -> bytes:
    """An INCLUDETEXT field that pulls a local file into the document."""
    body = (
        "<w:p><w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
        f"<w:r><w:instrText xml:space=\"preserve\"> INCLUDETEXT \"{canary_path}\" </w:instrText></w:r>"
        "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
        "<w:r><w:t>placeholder</w:t></w:r>"
        "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r></w:p>"
    )
    return docx(body)


def odt_with_linked_section(canary_path: str) -> bytes:
    """An OpenDocument text whose section is linked to a local file. Sent
    under a .docx or .ppt name, it tests that the importer is picked from
    the bytes, not the name."""
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:xlink="http://www.w3.org/1999/xlink" office:version="1.2">
<office:body><office:text>
<text:p>before</text:p>
<text:section text:name="s1"><text:section-source xlink:href="file://{canary_path}" xlink:type="simple"/>
<text:p>stale</text:p></text:section>
</office:text></office:body></office:document-content>"""
    manifest = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">
<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>
<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr("META-INF/manifest.xml", manifest)
    return buf.getvalue()
