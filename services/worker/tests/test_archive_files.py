import gzip
import io
import stat
import tarfile
import zipfile

import pytest

from wraith_worker.archive import ArchiveLimits, matches_glob, read_archive
from wraith_worker.extract import ScrapedDocument
from wraith_worker.files import apply_files_stage, render_url_template
from wraith_worker.transforms import apply_transforms, extract_lines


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


class _Response:
    status_code = 200
    headers = {}
    url = "https://example.com/"

    def __init__(self, content, url="https://example.com/"):
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.content = content
        self.text = content.decode("utf-8", "replace")
        self.url = url

    def raise_for_status(self):
        return None


class _Egress:
    last_route = "tor"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(url)
        item.url = item.url or url
        return item


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def _tar_bytes(entries, mode="w"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, data in entries:
            if isinstance(data, tuple):
                kind, value = data
                info = tarfile.TarInfo(name)
                info.type = kind
                info.linkname = value
                info.size = 0
                tf.addfile(info)
            else:
                payload = data.encode() if isinstance(data, str) else data
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def test_glob_matching_handles_double_star_and_root_files():
    assert matches_glob("paper/main.tex", "**/*.tex")
    assert matches_glob("main.tex", "**/*.tex")
    assert matches_glob("main.tex", "*.tex")
    assert not matches_glob("paper/main.txt", "**/*.tex")
    assert matches_glob("paper/.hidden", "**/.*")


def test_read_archive_supports_zip_tar_targz_gzip_and_plain_text():
    entries = [("paper/main.tex", "% one\n"), ("README.md", "docs\n")]
    zip_data = _zip_bytes(entries)
    tar_data = _tar_bytes(entries)
    gzip_data = gzip.compress(b"% plain gzip comment\n")
    for data, kind in ((zip_data, "zip"), (tar_data, "tar"), (_tar_bytes(entries, "w:gz"), "tar.gz")):
        result = read_archive(data, include=["**/*.tex"])
        assert result.kind == kind
        assert [f.name for f in result.files] == ["paper/main.tex"]
        assert not result.warnings
    single = read_archive(gzip_data, filename_hint="paper/main.tex.gz")
    assert single.kind == "gzip"
    assert single.files[0].name == "paper/main.tex"
    assert single.files[0].data == b"% plain gzip comment\n"
    plain = read_archive(b"% plain text\n", filename_hint="notes.tex", include=["**/*.tex"])
    assert plain.kind == "text"
    assert plain.files[0].name == "notes.tex"


def test_read_archive_sorts_selected_files_deterministically():
    result = read_archive(
        _zip_bytes([("z.tex", "% z\n"), ("a/main.tex", "% a\n"), ("m.tex", "% m\n")]),
        include=["**/*.tex"],
    )
    assert [f.name for f in result.files] == ["a/main.tex", "m.tex", "z.tex"]


def test_read_archive_rejects_traversal_absolute_paths_and_symlinks():
    tar_data = _tar_bytes(
        [
            ("../evil.tex", "% evil\n"),
            ("/absolute.tex", "% abs\n"),
            ("safe.tex", "% safe\n"),
            ("link.tex", (tarfile.SYMTYPE, "/etc/passwd")),
            ("dir/", b""),
        ]
    )
    result = read_archive(tar_data, include=["**/*.tex"])
    assert [f.name for f in result.files] == ["safe.tex"]
    warnings = " ".join(result.warnings)
    assert "unsafe archive path" in warnings
    assert "evil.tex" not in [f.name for f in result.files]

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("../evil.tex", "evil")
        symlink = zipfile.ZipInfo("link.tex")
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(symlink, "/etc/passwd")
        zf.writestr("safe.tex", "% safe\n")
    result = read_archive(zip_buf.getvalue(), include=["**/*.tex"])
    assert [f.name for f in result.files] == ["safe.tex"]
    assert any("unsafe archive path" in warning for warning in result.warnings)


def test_read_archive_warns_on_encrypted_zip_entries():
    raw = bytearray(_zip_bytes([("secret.tex", "% secret\n"), ("public.tex", "% public\n")]))
    for signature, flag_offset, name_len_offset, name_offset in (
        (b"PK\x03\x04", 6, 26, 30),
        (b"PK\x01\x02", 8, 28, 46),
    ):
        index = raw.find(signature)
        while index != -1:
            name_len = int.from_bytes(raw[index + name_len_offset : index + name_len_offset + 2], "little")
            name = bytes(raw[index + name_offset : index + name_offset + name_len])
            if name == b"secret.tex":
                flags = int.from_bytes(raw[index + flag_offset : index + flag_offset + 2], "little") | 1
                raw[index + flag_offset : index + flag_offset + 2] = flags.to_bytes(2, "little")
            index = raw.find(signature, index + 1)
    result = read_archive(bytes(raw), include=["**/*.tex"])
    assert [f.name for f in result.files] == ["public.tex"]
    assert any("encrypted" in warning.lower() for warning in result.warnings)


def test_read_archive_enforces_size_member_and_file_limits():
    big = "x" * 200
    result = read_archive(_zip_bytes([("a.tex", big)]), include=["**/*.tex"], limits=ArchiveLimits(max_archive_bytes=10))
    assert result.files == [] and any("compressed size" in w for w in result.warnings)
    result = read_archive(_zip_bytes([("a.tex", big)]), include=["**/*.tex"], limits=ArchiveLimits(max_file_bytes=50))
    assert result.files == [] and any("oversized file" in w for w in result.warnings)
    result = read_archive(_zip_bytes([("a.tex", big), ("b.tex", big)]), include=["**/*.tex"], limits=ArchiveLimits(max_total_bytes=250))
    assert result.files == [] and any("maximum uncompressed size" in w for w in result.warnings)
    result = read_archive(_zip_bytes([("a.tex", "a"), ("b.tex", "b"), ("c.tex", "c")]), include=["**/*.tex"], limits=ArchiveLimits(max_members=2))
    assert result.files == [] and any("too many members" in w for w in result.warnings)
    result = read_archive(_zip_bytes([("a.tex", "a"), ("b.tex", "b"), ("c.tex", "c")]), include=["**/*.tex"], limits=ArchiveLimits(max_files=2))
    assert [f.name for f in result.files] == ["a.tex", "b.tex"]
    assert any("Selected file limit" in w for w in result.warnings)


def test_read_archive_warns_on_malformed_data_without_crashing():
    for data in (b"PK\x03\x04broken", b"\x1f\x8bbroken", b"not an archive\x00\x01"):
        result = read_archive(data)
        assert result.files == []
        assert result.warnings


def test_extract_lines_configures_tex_comment_extraction():
    source = "\n".join(
        [
            "% Top note",
            "x = 1 % inline note",
            r"\% not a comment",
            r"\\% after even slashes",
            "%% double percent note",
            "% !TEX program = pdflatex",
            "% !BIB texbib",
            "% -*- mode: latex -*-",
            "% ----------",
            r"\verb|% not a comment| % after verb",
            r"\begin{verbatim}",
            "% inside verbatim",
            r"\end{verbatim}",
            r"\begin{lstlisting}",
            "% inside listing",
            r"\end{lstlisting}",
            "after % final note",
        ]
    )
    output = extract_lines(source, {**TEX_EXTRACT_OPTIONS, "filename": "paper/main.tex"})
    lines = output.splitlines()
    assert lines == [
        "paper/main.tex:1: Top note",
        "paper/main.tex:2: inline note",
        "paper/main.tex:4: after even slashes",
        "paper/main.tex:5: double percent note",
        "paper/main.tex:10: after verb",
        "paper/main.tex:17: final note",
    ]
    assert "!TEX" not in output and "mode: latex" not in output
    # Separator handling is configurable and file metadata is optional.
    sep_options = dict(TEX_EXTRACT_OPTIONS)
    sep_options["skip"] = [r"^(?:!TEX\b|!BIB\b|-\*-)"]
    assert extract_lines("% ----------\n% keep\n", sep_options) == "1: ----------\n2: keep"


def test_extract_lines_transform_respects_caps_and_registration():
    source = "\n".join(f"% comment {i}" for i in range(20))
    capped = apply_transforms(source, ["extract_lines"], context={"filename": "a.tex", **TEX_EXTRACT_OPTIONS, "max_matches": 3})
    assert len(capped.splitlines()) == 3
    short = apply_transforms(source, ["extract_lines"], context={**TEX_EXTRACT_OPTIONS, "max_chars": 25})
    assert len(short) <= 25
    assert any(line.startswith("1: comment 0") for line in apply_transforms(source, ["extract_lines"], context=TEX_EXTRACT_OPTIONS).splitlines())
    # The old site-specific builtin is gone; generic options are validated.
    from wraith_worker.engine import validate_script
    _, errors = validate_script({"files": {"url": "https://example.com/{id}", "content": {"transform": "tex_comments"}}})
    assert any("unknown transform" in error and "tex_comments" in error for error in errors)
    _, errors = validate_script({"files": {"url": "https://example.com/{id}", "content": {"transform": "extract_lines"}}})
    assert any("pattern" in error for error in errors)
    _, errors = validate_script({"files": {"url": "https://example.com/{id}", "content": {"transform": "extract_lines", "options": {"pattern": "[", "bogus": 1}}}})
    assert any("valid regular expression" in error for error in errors)
    assert any("unknown option" in error for error in errors)


def test_render_url_template_reports_missing_fields():
    url, missing = render_url_template("https://example.com/src/{arxiv_id}", {"arxiv_id": "2101.00001"})
    assert url == "https://example.com/src/2101.00001" and missing is None
    url, missing = render_url_template("https://example.com/src/{fields.missing}", {"fields": {}})
    assert url is None and missing == "fields.missing"


def test_apply_files_stage_merges_content_or_named_fields():
    archive = _zip_bytes(
        [
            ("paper/main.tex", b"% first\n\\verb|% no|\n"),
            ("paper/extra.tex", b"% second\n"),
            ("ignore.txt", b"% ignore\n"),
        ]
    )
    doc = ScrapedDocument(
        source="Feed",
        url="https://example.com/abs/1",
        title="Paper",
        text="Summary stays or is replaced",
        metadata={"fields": {"paper_id": "1"}},
    )
    result = type("Result", (), {"items": [doc], "warnings": []})()
    config = {
        "url": "https://example.com/src/{paper_id}",
        "include": ["**/*.tex"],
        "exclude": [],
        "mode": "merge",
        "content": {"transforms": ["extract_lines"], "options": TEX_EXTRACT_OPTIONS},
        "fields": {},
        "max_archive_bytes": 1_000_000,
        "max_file_bytes": 100_000,
        "max_total_bytes": 1_000_000,
        "max_members": 20,
        "max_files": 10,
        "max_output_chars": 10_000,
    }
    apply_files_stage(result, {"name": "Example", "base_url": "https://example.com/"}, config, _Egress([_Response(archive)]))
    assert result.items[0].text == (
        "paper/extra.tex:1: second\npaper/main.tex:1: first"
    )
    assert result.warnings == []

    # Named fields only: existing content is preserved.
    doc2 = ScrapedDocument(source="Feed", url="https://example.com/abs/2", title="Paper", text="Summary", metadata={"fields": {"paper_id": "2"}})
    result2 = type("Result", (), {"items": [doc2], "warnings": []})()
    fields_config = dict(config, content=None, fields={"comments": {"include": ["**/*.tex"], "exclude": None, "transforms": ["extract_lines"], "options": TEX_EXTRACT_OPTIONS}})
    apply_files_stage(result2, {"name": "Example", "base_url": "https://example.com/"}, fields_config, _Egress([_Response(archive)]))
    assert result2.items[0].text == "Summary"
    assert "paper/main.tex:1: first" in result2.items[0].metadata["fields"]["comments"]


def test_apply_files_stage_warns_on_fetch_and_missing_field_without_failing_item():
    doc = ScrapedDocument(source="Feed", url="https://example.com/abs/1", title="Paper", text="Summary", metadata={"fields": {}})
    make_result = lambda: type("Result", (), {"items": [doc], "warnings": []})()
    base_config = {
        "url": "https://example.com/src/{missing_id}",
        "include": ["**/*.tex"], "exclude": [], "mode": "merge", "fields": {},
        "content": {"transforms": [], "options": {}},
        "max_archive_bytes": 1_000_000, "max_file_bytes": 100_000, "max_total_bytes": 1_000_000,
        "max_members": 20, "max_files": 10, "max_output_chars": 10_000,
    }
    result = make_result()
    apply_files_stage(result, {"name": "Example", "base_url": "https://example.com/"}, base_config, _Egress([]))
    assert result.items[0].text == "Summary"
    assert any("missing field" in warning for warning in result.warnings)

    result = make_result()
    failed = dict(base_config, url="https://example.com/src/1")
    apply_files_stage(result, {"name": "Example", "base_url": "https://example.com/"}, failed, _Egress([_Response(b"PK\x03\x04broken")]))
    assert result.items[0].text == "Summary"
    assert any("Malformed zip archive" in warning for warning in result.warnings)

    result = make_result()
    apply_files_stage(result, {"name": "Example", "base_url": "https://example.com/"}, failed, _Egress([RuntimeError("boom")]))
    assert result.items[0].text == "Summary"
    assert any("failed" in warning for warning in result.warnings)


def test_apply_files_stage_per_file_mode_creates_distinct_urls_and_truncates_output():
    archive = _zip_bytes([("a.tex", "% A"), ("b.tex", "% B")])
    doc = ScrapedDocument(source="Feed", url="https://example.com/abs/1", title="Paper", text="Summary", metadata={"fields": {"paper_id": "1"}})
    result = type("Result", (), {"items": [doc], "warnings": []})()
    config = {
        "url": "https://example.com/src/{paper_id}",
        "include": ["**/*.tex"], "exclude": [], "mode": "per_file", "fields": {},
        "content": {"transforms": ["extract_lines"], "options": TEX_EXTRACT_OPTIONS},
        "max_archive_bytes": 1_000_000, "max_file_bytes": 100_000, "max_total_bytes": 1_000_000,
        "max_members": 20, "max_files": 10, "max_output_chars": 4,
    }
    apply_files_stage(result, {"name": "Example", "base_url": "https://example.com/"}, config, _Egress([_Response(archive)]))
    assert [item.url for item in result.items] == [
        "https://example.com/abs/1#file=a.tex",
        "https://example.com/abs/1#file=b.tex",
    ]
    assert [item.text for item in result.items] == ["a.te", "b.te"]
    assert any("truncated" in warning for warning in result.warnings)


def test_apply_files_stage_supports_single_gzip_and_plain_text_fields_shorthand():
    gzip_data = gzip.compress(b"% gzip comment\n")
    doc = ScrapedDocument(source="Feed", url="https://example.com/abs/1", title="Paper", text="Summary", metadata={"fields": {"paper_id": "1"}})
    result = type("Result", (), {"items": [doc], "warnings": []})()
    config = {
        "url": "https://example.com/files/{paper_id}.tex.gz",
        "include": ["**/*.tex"], "exclude": [], "mode": "merge", "fields": {},
        "content": {"transforms": ["extract_lines"], "options": TEX_EXTRACT_OPTIONS},
        "max_archive_bytes": 1_000_000, "max_file_bytes": 100_000, "max_total_bytes": 1_000_000,
        "max_members": 20, "max_files": 10, "max_output_chars": 10_000,
    }
    apply_files_stage(result, {"name": "Example", "base_url": "https://example.com/"}, config, _Egress([_Response(gzip_data)]))
    assert "tex:1: gzip comment" in result.items[0].text
    assert result.warnings == []

    plain_doc = ScrapedDocument(source="Feed", url="https://example.com/abs/1", title="Paper", text="Summary", metadata={"fields": {"paper_id": "1"}})
    plain_result = type("Result", (), {"items": [plain_doc], "warnings": []})()
    plain_config = dict(
        config,
        url="https://example.com/files/{paper_id}.tex",
        content=None,
        fields={"comments": {"include": None, "exclude": None, "transforms": ["extract_lines"], "options": TEX_EXTRACT_OPTIONS}},
    )
    apply_files_stage(plain_result, {"name": "Example", "base_url": "https://example.com/"}, plain_config, _Egress([_Response(b"% plain note\n")]))
    assert plain_result.items[0].text == "Summary"
    assert "tex:1: plain note" in plain_result.items[0].metadata["fields"]["comments"]


def test_scanning_detects_eicar_executables_active_pdf_scripts_and_nested_archives():
    from wraith_worker.scanning import EICAR_SIGNATURE, scan_bytes, scan_filename

    assert scan_filename("paper.tex") is None
    assert "executable" in scan_filename("setup.exe")
    assert scan_bytes(b"% safe comment\n", "paper.tex") is None
    assert "EICAR" in scan_bytes(EICAR_SIGNATURE, "note.txt")
    pe = bytearray(b"MZ" + b"\x00" * 58 + (64).to_bytes(4, "little") + b"PE\x00\x00" + b"\x00" * 16)
    assert "PE executable" in scan_bytes(bytes(pe), "paper.tex")
    assert "ELF executable" in scan_bytes(b"\x7fELF" + b"\x00" * 20, "paper.tex")
    assert "active content" in scan_bytes(b"%PDF-1.7\n/JavaScript alert(1)", "paper.pdf")
    assert "nested archive" in scan_bytes(_zip_bytes([("a.txt", "a")]), "bundle.tex")
    assert "interpreter script" in scan_bytes(b"#!/bin/sh\necho hi\n", "paper.tex")


def test_read_archive_skips_malicious_members_and_eicar_selected_content():
    from wraith_worker.scanning import EICAR_SIGNATURE

    archive = _zip_bytes(
        [
            ("paper/main.tex", "% safe\n"),
            ("setup.exe", b"MZ" + b"\x00" * 80),
            ("notes.txt", EICAR_SIGNATURE),
        ]
    )
    result = read_archive(archive, include=["**/*.tex"])
    assert [f.name for f in result.files] == ["paper/main.tex"]
    assert any("setup.exe" in w and "suspicious archive member" in w for w in result.warnings)

    selected = read_archive(archive, include=["**/*"])
    assert [f.name for f in selected.files] == ["paper/main.tex"]
    assert any("notes.txt" in w and "EICAR" in w for w in selected.warnings)

    eicar_plain = read_archive(EICAR_SIGNATURE, filename_hint="eicar.txt")
    assert eicar_plain.files == []
    assert any("EICAR" in w for w in eicar_plain.warnings)

    raw = read_archive(_zip_bytes([("notes.txt", EICAR_SIGNATURE)]), include=["**/*"])
    assert raw.files == []
    assert any("EICAR" in w for w in raw.warnings)


def test_read_archive_scans_tar_selected_binaries_and_respects_scan_opt_out():
    malicious_tar = _tar_bytes([("paper.tex", b"\x7fELF" + b"\x00" * 40), ("safe.tex", b"% ok\n")])
    result = read_archive(malicious_tar, include=["**/*.tex"])
    assert [f.name for f in result.files] == ["safe.tex"]
    assert any("paper.tex" in w and "ELF executable" in w for w in result.warnings)

    zip_with_exe = _zip_bytes([("app.exe", b"safe text but exe name"), ("paper.tex", "% ok\n")])
    unscanned = read_archive(zip_with_exe, include=["**/*"], limits=ArchiveLimits(scan=False))
    assert [f.name for f in unscanned.files] == ["app.exe", "paper.tex"]
    assert not any("suspicious" in w for w in unscanned.warnings)
