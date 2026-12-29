import bz2
import gzip
import io
import json
import lzma
import zipfile
from xml.sax.saxutils import escape

import pytest

from wraith_worker.archive import ArchiveLimits, read_archive
from wraith_worker.files import apply_files_stage
from wraith_worker.extract import ScrapedDocument


TEX_EXTRACT_OPTIONS = {
    "pattern": r"(?:^|[^\\])(?:\\\\)*%(?P<value>.*)$",
    "group": "value",
    "ignore_blocks": [
        {
            "start": r"\\begin\{(verbatim\*?|Verbatim|lstlisting|minted|alltt)\}",
            "end": r"\\end\{(verbatim\*?|Verbatim|lstlisting|minted|alltt)\}",
        }
    ],
    "ignore_inline": [r"(?<!\\)\\verb\*?([^\sA-Za-z])(.*?)\1"],
    "strip": r"^[%\s]+",
    "trim": True,
    "skip": [
        r"^(?:!TEX\b|!BIB\b|-\*-)",
        r"^[-=_*~#.\s]{2,}$",
    ],
    "ignore_empty": True,
    "max_matches": 200,
    "max_chars": 20_000,
}


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            if isinstance(data, str):
                data = data.encode("utf-8")
            zf.writestr(name, data)
    return buf.getvalue()


def _tar(entries, mode="w"):
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, data in entries:
            payload = data.encode() if isinstance(data, str) else data
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def _docx(paragraphs=("Hello DOCX", "Second paragraph")):
    body = "".join(
        f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>" for text in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    return _zip(
        [
            ("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'),
            ("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'),
            ("word/document.xml", document),
        ]
    )


def _xlsx():
    workbook = (
        '<?xml version="1.0"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Sales" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>'
    )
    shared = (
        '<?xml version="1.0"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>Item</t></si><si><t>Widget</t></si></sst>"
    )
    sheet = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Inline</t></is></c><c r="B2" t="s"><v>1</v></c></row>'
        "</sheetData></worksheet>"
    )
    return _zip(
        [
            ("xl/workbook.xml", workbook),
            ("xl/_rels/workbook.xml.rels", rels),
            ("xl/sharedStrings.xml", shared),
            ("xl/worksheets/sheet1.xml", sheet),
        ]
    )


def _pptx():
    presentation = '<?xml version="1.0"?><p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    slide = (
        '<?xml version="1.0"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>'
        '<p:sp><p:txBody><a:p><a:r><a:t>Slide title</a:t></a:r></a:p>'
        '<a:p><a:r><a:t>Bullet point</a:t></a:r></a:p></p:txBody></p:sp>'
        "</p:spTree></p:cSld></p:sld>"
    )
    return _zip([("ppt/presentation.xml", presentation), ("ppt/slides/slide1.xml", slide)])


def _odt():
    content = (
        '<?xml version="1.0"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        "<office:body><office:text><text:h>Heading</text:h><text:p>Hello ODT</text:p></office:text></office:body>"
        "</office:document-content>"
    )
    return _zip(
        [
            ("mimetype", "application/vnd.oasis.opendocument.text"),
            ("content.xml", content),
        ]
    )


def _ods():
    content = (
        '<?xml version="1.0"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        "<office:body><office:spreadsheet>"
        '<table:table table:name="Costs">'
        '<table:table-row><table:table-cell office:value-type="string"><text:p>Label</text:p></table:table-cell>'
        '<table:table-cell office:value-type="float" office:value="12.5"/></table:table-row>'
        '<table:table-row><table:table-cell><text:p>Hosting</text:p></table:table-cell>'
        '<table:table-cell office:value="9"/></table:table-row>'
        "</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    return _zip(
        [
            ("mimetype", "application/vnd.oasis.opendocument.spreadsheet"),
            ("content.xml", content),
        ]
    )


def _epub():
    container = (
        '<?xml version="1.0"?>'
        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
        "</container>"
    )
    opf = (
        '<?xml version="1.0"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<manifest>'
        '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>'
        '</manifest>'
        '<spine><itemref idref="ch2"/><itemref idref="ch1"/></spine>'
        "</package>"
    )
    def chapter(text):
        return (
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head>'
            f"<body><h1>{text} heading</h1><p>{text} paragraph</p></body></html>"
        )
    return _zip(
        [
            ("mimetype", "application/epub+zip"),
            ("META-INF/container.xml", container),
            ("OEBPS/content.opf", opf),
            ("OEBPS/ch1.xhtml", chapter("First")),
            ("OEBPS/ch2.xhtml", chapter("Second")),
        ]
    )


def _pdf(text="Hello PDF"):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


@pytest.mark.parametrize(
    "compressor,suffix,suffix2,format_name",
    [
        (lambda data: bz2.compress(data), ".bz2", ".tar.bz2", "tar.bz2"),
        (lambda data: lzma.compress(data), ".xz", ".tar.xz", "tar.xz"),
        (lambda data: lzma.compress(data, format=lzma.FORMAT_ALONE), ".lzma", ".tar.lzma", "tar.lzma"),
    ],
)
def test_bzip2_xz_and_lzma_single_and_tar(compressor, suffix, suffix2, format_name):
    payload = b"% compressed comment\nline two\n"
    single = read_archive(compressor(payload), filename_hint=f"notes.tex{suffix}", include=["**/*.tex"])
    assert single.files and single.files[0].name == "notes.tex"
    assert b"compressed comment" in single.files[0].data
    tar_bytes = _tar([("paper/main.tex", "% tar comment\n")], mode="w")
    tar_compressed = compressor(tar_bytes)
    if format_name == "tar.lzma":
        # Python's tarfile has no standalone lzma mode; our reader decompresses then sniffs tar.
        result = read_archive(tar_compressed, filename_hint="bundle.tar.lzma", include=["**/*.tex"])
    else:
        result = read_archive(tar_compressed, filename_hint=f"bundle{suffix2}", include=["**/*.tex"])
    assert result.kind == format_name
    assert [f.name for f in result.files] == ["paper/main.tex"]
    assert b"% tar comment" in result.files[0].data


def test_zstd_single_and_tar_zst():
    import zstandard

    payload = b"% zstd comment\n"
    single = read_archive(zstandard.ZstdCompressor().compress(payload), filename_hint="notes.tex.zst", include=["**/*.tex"])
    assert single.kind == "zstd"
    assert [f.name for f in single.files] == ["notes.tex"]
    assert b"zstd comment" in single.files[0].data

    tar_zst = zstandard.ZstdCompressor().compress(_tar([("paper/main.tex", "% zstd tar\n"), ("x.txt", "x")]))
    result = read_archive(tar_zst, filename_hint="bundle.tar.zst", include=["**/*.tex"])
    assert result.kind == "tar.zst"
    assert [f.name for f in result.files] == ["paper/main.tex"]
    assert b"% zstd tar" in result.files[0].data


def test_7z_archive_selection_and_limits():
    import py7zr

    buf = io.BytesIO()
    with py7zr.SevenZipFile(buf, "w") as archive:
        archive.writestr("% seven zip comment\n", "paper/main.tex")
        archive.writestr("readme text", "README.txt")
    data = buf.getvalue()
    result = read_archive(data, filename_hint="bundle.7z", include=["**/*.tex"])
    assert result.kind == "7z"
    assert [f.name for f in result.files] == ["paper/main.tex"]
    assert b"seven zip comment" in result.files[0].data
    limited = read_archive(data, filename_hint="bundle.7z", include=["**/*.tex"], limits=ArchiveLimits(max_total_bytes=5))
    assert limited.files == []
    assert any("maximum uncompressed size" in warning for warning in limited.warnings)


@pytest.mark.parametrize(
    "filename,payload,kind,expected",
    [
        ("data.csv", "name,value\nalpha,1\nbeta,2\n", "csv", "alpha,1"),
        ("data.tsv", "name\tvalue\nalpha\t1\n", "tsv", "alpha\t1"),
        ("data.jsonl", '{"name":"alpha"}\n{"name":"beta"}\n', "jsonl", '"alpha"'),
        ("data.ndjson", '{"name":"alpha"}\n', "jsonl", '"alpha"'),
        ("data.json", '{"name":"alpha","items":[1,2]}', "json", '"items"'),
        ("data.xml", '<?xml version="1.0"?><root><item>alpha</item></root>', "xml", "<item>alpha</item>"),
    ],
)
def test_structured_text_formats_are_classified_and_preserved(filename, payload, kind, expected):
    result = read_archive(payload.encode(), filename_hint=filename)
    assert not result.warnings
    assert result.files and result.files[0].kind == kind
    assert expected in result.files[0].data.decode()


def test_invalid_json_and_xml_text_are_warned_and_skipped():
    bad_json = read_archive(b'{"broken": ', filename_hint="data.json")
    assert bad_json.files == []
    assert any("Invalid JSON" in warning for warning in bad_json.warnings)
    bad_xml = read_archive(b"<root><unclosed>", filename_hint="data.xml")
    assert bad_xml.files == []
    assert any("Invalid or unsafe XML" in warning for warning in bad_xml.warnings)
    bad_jsonl = read_archive(b'{"a":1}\nnot-json\n', filename_hint="data.jsonl")
    assert bad_jsonl.files == []
    assert any("Invalid JSON Lines" in warning for warning in bad_jsonl.warnings)


@pytest.mark.parametrize(
    "filename,builder,kind,needles",
    [
        ("report.docx", _docx, "docx", ["Hello DOCX", "Second paragraph"]),
        ("sheet.xlsx", _xlsx, "xlsx", ["==> Sales <==", "Item\t42", "Inline\tWidget"]),
        ("slides.pptx", _pptx, "pptx", ["Slide title", "Bullet point"]),
        ("doc.odt", _odt, "odt", ["Heading", "Hello ODT"]),
        ("sheet.ods", _ods, "ods", ["==> Costs <==", "Label\t12.5", "Hosting\t9"]),
        ("book.epub", _epub, "epub", ["Second heading", "Second paragraph", "First heading"]),
    ],
)
def test_office_opendocument_and_epub_documents_extract_text(filename, builder, kind, needles):
    data = builder()
    result = read_archive(data, filename_hint=filename)
    assert result.kind == kind
    assert not result.warnings, result.warnings
    assert result.files and result.files[0].kind == kind
    assert result.files[0].name == filename
    text = result.files[0].data.decode()
    for needle in needles:
        assert needle in text


def test_epub_spine_order_is_preserved():
    result = read_archive(_epub(), filename_hint="book.epub")
    text = result.files[0].data.decode()
    assert text.index("Second heading") < text.index("First heading")


def test_pdf_text_extraction():
    result = read_archive(_pdf("Hello PDF from Wraith"), filename_hint="paper.pdf")
    assert result.kind == "pdf"
    assert result.files and result.files[0].kind == "pdf"
    assert result.files[0].name == "paper.pdf"
    assert "Hello PDF from Wraith" in result.files[0].data.decode()
    assert not result.warnings


def test_document_formats_are_supported_inside_archives_and_scanned_for_macros():
    docx = _docx(("Nested DOCX text",))
    pdf = _pdf("Nested PDF text")
    archive = _zip([("docs/report.docx", docx), ("docs/paper.pdf", pdf), ("notes.txt", "safe")])
    result = read_archive(archive, filename_hint="bundle.zip", include=["**/*.docx", "**/*.pdf"])
    by_name = {f.name: f for f in result.files}
    assert set(by_name) == {"docs/report.docx", "docs/paper.pdf"}
    assert "Nested DOCX text" in by_name["docs/report.docx"].data.decode()
    assert "Nested PDF text" in by_name["docs/paper.pdf"].data.decode()

    macro_docx = _zip([("word/document.xml", "<w:document/>"), ("word/vbaProject.bin", b"macro")])
    macro_result = read_archive(macro_docx, filename_hint="macro.docx")
    assert macro_result.kind == "docx"
    assert macro_result.files == []
    assert any("macro" in warning.lower() or "suspicious" in warning.lower() for warning in macro_result.warnings)

    active_pdf = _pdf().replace(b"%%EOF", b"%%EOF\n% /JavaScript alert(1)") 
    # Put the active marker inside the PDF body so scanning sees it.
    active_pdf = active_pdf[:-20] + b" /JavaScript\n" + active_pdf[-20:]
    active_result = read_archive(active_pdf, filename_hint="active.pdf")
    assert active_result.files == []
    assert any("PDF with active content" in warning or "suspicious" in warning.lower() for warning in active_result.warnings)


def test_files_stage_extracts_documents_and_structured_text_into_items():
    class Response:
        status_code = 200
        headers = {}
        def __init__(self, content, url):
            self.content = content
            self.text = ""
            self.url = url
        def raise_for_status(self):
            return None
    class Egress:
        last_route = "tor"
        def __init__(self, responses):
            self.responses = list(responses)
        def request(self, method, url, **kwargs):
            item = self.responses.pop(0)
            if isinstance(item, bytes):
                return Response(item, url)
            return item(url)

    config = {
        "url": "https://example.com/{item_id}",
        "include": ["**/*"], "exclude": [], "mode": "merge", "fields": {},
        "content": {"transforms": [], "options": {}},
        "max_archive_bytes": 5_000_000, "max_file_bytes": 5_000_000, "max_total_bytes": 5_000_000,
        "max_members": 50, "max_files": 10, "max_output_chars": 100_000, "scan": True,
    }
    for filename, payload, expected in (
        ("report.docx", _docx(("Stage DOCX",)), "Stage DOCX"),
        ("sheet.xlsx", _xlsx(), "Inline\tWidget"),
        ("book.epub", _epub(), "Second paragraph"),
        ("paper.pdf", _pdf("Stage PDF"), "Stage PDF"),
        ("data.csv", b"name,value\nalpha,1\n", "alpha,1"),
        ("data.xml", b"<root>stage-xml</root>", "stage-xml"),
    ):
        doc = ScrapedDocument(source="Files", url=f"https://example.com/{filename}", title="Item", text="summary", metadata={"fields": {"item_id": filename}})
        result = type("Result", (), {"items": [doc], "warnings": []})()
        egress = Egress([lambda url, payload=payload: Response(payload, url)])
        # Use an archive whose single selected member carries the payload so tests cover the generic files stage.
        container = _zip([(filename, payload)])
        egress = Egress([container])
        apply_files_stage(result, {"name": "Files", "base_url": "https://example.com/"}, config, egress)
        assert result.items[0].text and expected in result.items[0].text, (filename, result.items[0].text[:200])


def test_document_output_is_capped_during_extraction():
    long_docx = _docx(("x" * 2000, "y" * 2000))
    result = read_archive(
        long_docx,
        filename_hint="long.docx",
        limits=ArchiveLimits(max_output_chars=100),
    )
    assert result.files and len(result.files[0].data) <= 100
    assert any("truncated" in warning for warning in result.warnings)


def test_large_structured_text_skips_expensive_deep_validation():
    from wraith_worker.documents import classify_text

    huge_xml = "<root>" + ("<item>x</item>" * 200) + "</root>"
    assert classify_text("large.xml", huge_xml, validate_limit=10) == ("xml", None)
    assert classify_text("large.json", '{"a": 1}', validate_limit=2) == ("json", None)
    # Small payloads are still validated.
    assert classify_text("bad.json", '{"a": :}', validate_limit=1000) == ("json", "Invalid JSON.")


def test_files_stage_strips_utf8_bom_from_csv_content():
    class Response:
        status_code = 200
        headers = {}
        def __init__(self, content, url):
            self.content = content
            self.text = ""
            self.url = url
        def raise_for_status(self):
            return None
    class Egress:
        last_route = "tor"
        def request(self, method, url, **kwargs):
            return Response(_zip([("data.csv", b"\xef\xbb\xbfname,value\nalpha,1\n")]), url)

    doc = ScrapedDocument(source="Files", url="https://example.com/data.csv", title="Data", text="summary", metadata={"fields": {"item_id": "1"}})
    result = type("Result", (), {"items": [doc], "warnings": []})()
    config = {
        "url": "https://example.com/{item_id}", "include": ["**/*"], "exclude": [],
        "mode": "merge", "fields": {}, "content": {"transforms": [], "options": {}},
        "max_archive_bytes": 1_000_000, "max_file_bytes": 1_000_000, "max_total_bytes": 1_000_000,
        "max_members": 20, "max_files": 5, "max_output_chars": 10_000, "scan": True,
    }
    apply_files_stage(result, {"name": "Files", "base_url": "https://example.com/"}, config, Egress())
    assert result.items[0].text.startswith("name,value")


def test_live_format_manifest_covers_all_supported_formats_and_licenses():
    import yaml
    from pathlib import Path

    manifest = yaml.safe_load((Path(__file__).resolve().parents[3] / "examples" / "live-format-sources.yaml").read_text())
    entries = manifest["sources"]
    required = {
        "bzip2", "xz", "lzma", "zstd", "tar.bz2", "tar.xz", "tar.zst",
        "7z", "csv", "tsv", "jsonl", "json", "xml",
        "docx", "xlsx", "pptx", "odt", "ods", "epub", "pdf",
    }
    formats = {entry["format"] for entry in entries}
    assert required <= formats
    for entry in entries:
        assert entry["url"].startswith("https://")
        assert entry["license"] and entry["license_url"].startswith("https://")
        assert entry["filename"] and entry["expect"]
