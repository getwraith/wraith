import pytest

from wraith_core.items import Item
from wraith_core.sandbox import SandboxError, render_template, run_python_step, validate_template
from wraith_core.workflow import (
    WorkflowError,
    load_workflow,
    preview_workflow,
    run_workflow,
    validate_workflow,
)

BASE = """
version: 1
inputs:
  max_items: 40
steps:
  - id: keep
    type: filter
    when: "{{ 'cel' in (item.title | lower) }}"
  - id: normalize
    type: set
    fields:
      title: "{{ item.title | trim }}"
      category: "{{ item.category | default('uncategorised') }}"
  - id: dedupe
    type: dedupe
    by: [url, title]
  - id: cap
    type: limit
    max: "{{ inputs.max_items }}"
"""


def items():
    return [
        Item(title=" CEL update ", url="https://a", content="body", source="Alpha"),
        Item(title="cel news", url="https://b", content="body", source="Alpha"),
        Item(title="other", url="https://c", content="body"),
        Item(title="CEL update", url="https://a", content="body", source="Alpha"),
    ]


def test_basic_workflow_filters_normalises_dedupes_and_caps():
    result = preview_workflow(load_workflow(BASE), items())
    assert result["count"] == 2
    assert [item["title"] for item in result["items"]] == ["CEL update", "cel news"]
    assert result["items"][0]["fields"]["category"] == "uncategorised"
    assert [step["id"] for step in result["steps"]] == ["keep", "normalize", "dedupe", "cap"]
    assert result["steps"][2]["duplicates"] == 1


def test_condition_branches_merge_in_original_order():
    source = """
version: 1
steps:
  - id: branch
    type: condition
    when: "{{ 'update' in (item.title | lower) }}"
    then:
      - id: t
        type: set
        fields:
          source: "{{ 'yes' }}"
    else:
      - id: e
        type: set
        fields:
          source: "{{ 'no' }}"
"""
    result = run_workflow(load_workflow(source), items()[:3])
    assert [item.source for item in result.items] == ["yes", "no", "no"]
    branch = result.steps[0]
    assert branch["yes"] == 1 and branch["no"] == 2
    assert branch["then"][0]["out"] == 1


def test_python_step_can_transform_and_drop():
    source = """
version: 1
steps:
  - id: py
    type: python
    code: |
      def transform(item, ctx):
          item["title"] = item["title"].upper()
          return item if "OTHER" not in item["title"] else None
"""
    result = run_workflow(load_workflow(source), items())
    assert [item.title for item in result.items] == [" CEL UPDATE ", "CEL NEWS", "CEL UPDATE"]
    assert result.steps[0]["dropped"] == 1


def test_validation_reports_step_and_yaml_errors():
    errors = validate_workflow("steps:\n  - type: nope\n")
    assert any("unknown step type" in error for error in errors)
    errors = validate_workflow("steps:\n  - id: x\n    type: filter\n")
    assert any("when" in error for error in errors)
    with pytest.raises(WorkflowError):
        load_workflow("steps: [")

    bad_template = "steps:\n  - id: x\n    type: filter\n    when: '{{ item.__class__ }}'\n"
    errors = validate_workflow(bad_template)
    assert any("template" in error.lower() or "unsafe" in error.lower() for error in errors)


def test_duplicate_step_ids_rejected():
    source = """
version: 1
steps:
  - id: same
    type: filter
    when: "{{ true }}"
  - id: same
    type: filter
    when: "{{ true }}"
"""
    assert any("duplicate id" in error for error in validate_workflow(source))


def test_limit_is_clamped_and_ai_is_optional():
    source = """
version: 1
steps:
  - id: ai
    type: ai
    instruction: "Summarise."
  - id: cap
    type: limit
    max: 5000
"""
    result = preview_workflow(load_workflow(source), items())
    assert result["count"] == 4
    assert result["steps"][0]["skipped_ai"] is True
    assert result["steps"][1]["max"] == 500
    assert any("AI step skipped" in warning for warning in result["warnings"])


def test_analyzer_marks_and_filters_items():
    source = """
version: 1
steps:
  - id: ai
    type: ai
    keep_unrelated: false
"""
    def analyzer(item, options):
        return {"relevant": item.title.strip().lower().startswith("cel"), "summary": "s"}

    result = run_workflow(load_workflow(source), items(), analyzer=analyzer)
    assert len(result.items) == 3
    assert all(item.metadata["analysis"]["relevant"] for item in result.items)


def test_jinja_sandbox_blocks_dunder_and_undefined_errors_are_clear():
    with pytest.raises(SandboxError):
        validate_template("{{ item.__class__ }}", "when")
    assert render_template("{{ item.title | upper }}", {"title": "hi"}, {}) == "HI"
    with pytest.raises(SandboxError):
        render_template("{{ missing.value }}", {}, {})


def test_python_sandbox_blocks_imports_open_and_dunder():
    for code in (
        "import os\ndef transform(item, ctx):\n    return item",
        "def transform(item, ctx):\n    return open('/etc/passwd').read()",
        "def transform(item, ctx):\n    return item.__class__",
    ):
        with pytest.raises(SandboxError):
            run_python_step(code, {"title": "x"}, {})


def test_python_step_must_define_transform():
    with pytest.raises(SandboxError):
        run_python_step("x = 1", {"title": "x"}, {})


def test_python_step_allows_isinstance_type_hasattr():
    from wraith_core.sandbox import run_python_step

    item = {"title": "x", "content": "", "fields": {"nested": {"a": 1}}}
    result = run_python_step(
        """
def transform(item, ctx):
    value = item.get("fields", {}).get("nested")
    item["fields"]["checked"] = isinstance(value, dict) and hasattr(value, "get") and type(value) is dict
    return item
""",
        item,
        {},
    )
    assert result["fields"]["checked"] is True


def test_workflow_validation_rejects_unknown_python_names_before_preview():
    source = """
version: 1
steps:
  - id: bad
    type: python
    code: |
      def transform(item, ctx):
          return requests.get(item["url"])
"""
    errors = validate_workflow(source)
    assert any("Unsupported name 'requests'" in error for error in errors)
    a_i = "\n".join(["def transform(item, ctx):", "    return item if True else None"])
    assert validate_workflow("version: 1\nsteps:\n  - id: ok\n    type: python\n    code: |\n      " + a_i.replace("\n", "\n      ")) == []


def test_recipe_jsonld_pagination_and_shared_normalizers():
    from wraith_core.normalize import normalize_date, normalize_location, normalize_salary_range
    from wraith_worker.engine import run_http, validate_script
    from wraith_worker.transforms import apply_transforms

    assert normalize_date("18 december 2026") == "2026-12-18"
    assert normalize_date("2026-12-18T10:00:00Z") == "2026-12-18"
    assert normalize_salary_range(currency="EUR", minimum=4000, maximum=5000, period="per maand") == "€ 4000 - 5000 per maand"
    assert normalize_location("  Amsterdam \n  Centrum ") == "Amsterdam Centrum"
    assert apply_transforms("18 december 2026", ["date_iso"]) == "2026-12-18"
    assert apply_transforms("  Utrecht \n ", ["location"]) == "Utrecht"

    html = """<html><body>
      <script type="application/ld+json">{"@type":"JobPosting","datePosted":"2026-12-18","baseSalary":{"value":{"minValue":4000,"maxValue":5000,"currency":"EUR"}}}</script>
      <article><h2>Nurse</h2><p>Body</p></article>
    </body></html>"""
    recipe = {
        "steps": [{"action": "goto", "url": "/"}],
        "extract": {
            "item": "article",
            "fields": {"title": "h2", "content": "p"},
            "jsonld": {"posted_date": "datePosted", "salary_min": "baseSalary.value.minValue"},
            "paginate": {"next": "a.next", "max_pages": 99},
        },
    }
    script, errors = validate_script(recipe)
    assert errors == []
    assert script["extract"]["paginate"]["max_pages"] == 20

    class Egress:
        last_route = "tor"

        def get(self, url):
            class Response:
                status_code = 200
                url = "https://example.com/"
                text = html
            return Response()

    result = run_http({"name": "Jobs", "base_url": "https://example.com/"}, script, Egress())
    assert len(result.items) == 1
    assert result.items[0].metadata["fields"]["posted_date"] == "2026-12-18"
    assert result.items[0].metadata["fields"]["salary_min"] == "4000"


def test_number_transform_preserves_decimals_and_normalises_grouping():
    from wraith_worker.transforms import apply_transforms

    cases = {
        "468.0": "468.0",
        "1,336,718,015": "1336718015",
        "1.336.718.015": "1336718015",
        "1.336.718.015,50": "1336718015.50",
        "468,0": "468.0",
        "€ 1,234.50": "1234.50",
        "1 234,56": "1234.56",
        "-4,5": "-4.5",
        "1.4E7": "14000000",
        "2.5e-3": "0.0025",
        "n/a": "",
    }
    for raw, expected in cases.items():
        assert apply_transforms(raw, ["number"]) == expected


def test_workflow_sort_orders_numeric_strings_numerically():
    source = """
version: 1
steps:
  - id: sort_population
    type: sort
    by: fields.population
    order: desc
"""
    rows = [
        Item(title="A", url="https://a", fields={"population": "99900177"}),
        Item(title="B", url="https://b", fields={"population": "1336718015"}),
        Item(title="C", url="https://c", fields={"population": "9982000"}),
    ]
    result = run_workflow(load_workflow(source), rows)
    assert [item.title for item in result.items] == ["B", "A", "C"]


def test_python_step_hard_timeout_stops_infinite_loop(monkeypatch):
    import time
    import wraith_core.sandbox as sandbox

    monkeypatch.setattr(sandbox, "MAX_PYTHON_SECONDS", 0.5)
    started = time.monotonic()
    with pytest.raises(SandboxError, match="time limit"):
        run_python_step("def transform(item, ctx):\n    while True:\n        pass", {"title": "x"}, {})
    assert time.monotonic() - started < 3.0
