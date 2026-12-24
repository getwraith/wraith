"""WFL — Wraith workflow language: YAML steps + sandboxed Jinja.

The workflow source is text and is the canonical artifact. The agent and the
operator edit the same YAML; validation and previews make it safe to apply.
"""

from __future__ import annotations

import copy
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import yaml

from wraith_core.errors import public_error
from wraith_core.items import CORE_FIELDS, Item
from wraith_core.sandbox import (
    SandboxError,
    as_number,
    compile_python,
    render_template,
    run_python_step,
    truthy,
    validate_template,
)

MAX_WORKFLOW_CHARS = 200000
MAX_STEPS = 200
MAX_ITEMS = 500
STEP_TYPES = {"filter", "set", "dedupe", "sort", "limit", "condition", "ai", "python"}


class WorkflowError(ValueError):
    def __init__(self, errors: Iterable[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors) or "Invalid workflow.")


@dataclass
class Step:
    id: str
    type: str
    raw: Dict[str, Any]
    then: List["Step"] = field(default_factory=list)
    else_: List["Step"] = field(default_factory=list)

    def option(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)


@dataclass
class Workflow:
    version: int
    inputs: Dict[str, Any]
    steps: List[Step]
    source: str


@dataclass
class WorkflowResult:
    items: List[Item]
    steps: List[Dict[str, Any]]
    warnings: List[str]
    inputs: Dict[str, Any]


def _yaml_error(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    if mark is not None:
        return f"YAML line {mark.line + 1}, column {mark.column + 1}: {getattr(exc, 'problem', str(exc))}"
    return f"Invalid YAML: {exc}"


def _validate_steps(
    raw_steps: Any,
    path: str,
    errors: List[str],
    seen_ids: set,
    counter: List[int],
) -> List[Step]:
    if raw_steps is None:
        return []
    if not isinstance(raw_steps, list):
        errors.append(f"{path} must be a list of steps.")
        return []
    steps: List[Step] = []
    for index, entry in enumerate(raw_steps):
        here = f"{path}[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{here} must be an object.")
            continue
        step_type = str(entry.get("type") or "").strip()
        step_id = str(entry.get("id") or "").strip()
        if not step_id:
            counter[0] += 1
            step_id = f"step-{counter[0]}"
        if step_id in seen_ids:
            errors.append(f"{here}.id: duplicate id {step_id!r}.")
        seen_ids.add(step_id)
        if step_type not in STEP_TYPES:
            errors.append(f"{here}.type: unknown step type {step_type!r}.")
            continue
        if counter[0] > MAX_STEPS:
            errors.append(f"{here}: workflow exceeds {MAX_STEPS} steps.")
            break
        step = Step(id=step_id, type=step_type, raw=entry)
        if step_type in ("filter", "condition"):
            when = entry.get("when")
            if not isinstance(when, str) or not when.strip():
                errors.append(f"{here}.when: a Jinja expression is required.")
            else:
                try:
                    validate_template(when, f"{here}.when")
                except SandboxError as exc:
                    errors.append(str(exc))
        elif step_type == "set":
            fields = entry.get("fields")
            if not isinstance(fields, dict) or not fields:
                errors.append(f"{here}.fields: a non-empty mapping is required.")
            else:
                for key, value in fields.items():
                    if not isinstance(key, str) or not key:
                        errors.append(f"{here}.fields: keys must be non-empty strings.")
                        continue
                    try:
                        validate_template(str(value), f"{here}.fields.{key}")
                    except SandboxError as exc:
                        errors.append(str(exc))
        elif step_type == "dedupe":
            by = entry.get("by")
            if by is None:
                step.raw["by"] = ["url", "title"]
            elif not isinstance(by, list) or not by or not all(isinstance(v, str) for v in by):
                errors.append(f"{here}.by: must be a non-empty list of field names.")
        elif step_type == "sort":
            by = entry.get("by")
            if not isinstance(by, str) or not by.strip():
                errors.append(f"{here}.by: a field name is required.")
            order = str(entry.get("order", "desc")).lower()
            if order not in ("asc", "desc"):
                errors.append(f"{here}.order: must be asc or desc.")
        elif step_type == "limit":
            maximum = entry.get("max")
            if maximum is None:
                errors.append(f"{here}.max: a number or Jinja expression is required.")
            elif isinstance(maximum, str):
                try:
                    validate_template(maximum, f"{here}.max")
                except SandboxError as exc:
                    errors.append(str(exc))
            elif not isinstance(maximum, int):
                errors.append(f"{here}.max: must be an integer or Jinja expression.")
        elif step_type == "ai":
            instruction = entry.get("instruction")
            if instruction is not None and not isinstance(instruction, str):
                errors.append(f"{here}.instruction: must be a string.")
        elif step_type == "python":
            code = entry.get("code")
            try:
                compile_python(code)
            except SandboxError as exc:
                errors.append(f"{here}.code: {exc}")
        if step_type == "condition":
            if entry.get("then") is not None:
                step.then = _validate_steps(
                    entry.get("then"), f"{here}.then", errors, seen_ids, counter
                )
            if entry.get("else") is not None:
                step.else_ = _validate_steps(
                    entry.get("else"), f"{here}.else", errors, seen_ids, counter
                )
        steps.append(step)
    return steps


def load_workflow(source: str) -> Workflow:
    if not isinstance(source, str) or not source.strip():
        raise WorkflowError(["Workflow source is empty."])
    if len(source) > MAX_WORKFLOW_CHARS:
        raise WorkflowError([f"Workflow source exceeds {MAX_WORKFLOW_CHARS} characters."])
    try:
        data = yaml.safe_load(source)
    except yaml.YAMLError as exc:
        raise WorkflowError([_yaml_error(exc)]) from exc
    if not isinstance(data, dict):
        raise WorkflowError(["Workflow must be a YAML mapping."])
    errors: List[str] = []
    version = data.get("version", 1)
    if version != 1:
        errors.append("version: only version 1 is supported.")
    inputs = data.get("inputs") or {}
    if not isinstance(inputs, dict):
        errors.append("inputs: must be a mapping.")
        inputs = {}
    raw_steps = data.get("steps")
    if raw_steps is None:
        raw_steps = []
    steps = _validate_steps(raw_steps, "steps", errors, set(), [0])
    if errors:
        raise WorkflowError(errors)
    return Workflow(version=1, inputs=dict(inputs), steps=steps, source=source)


def validate_workflow(source: str) -> List[str]:
    try:
        load_workflow(source)
    except WorkflowError as exc:
        return exc.errors
    return []


def _samples(items: List[Item], limit: int = 3) -> List[Dict[str, Any]]:
    return [item.to_public(content_limit=300) for item in items[:limit]]


def _render(inputs: Dict[str, Any], template: Any, item: Item) -> Any:
    if isinstance(template, str):
        return render_template(template, item.to_mapping(), inputs)
    return template


def _condition(inputs: Dict[str, Any], template: str, item: Item) -> bool:
    return truthy(_render(inputs, template, item))


def _dedupe_key(item: Item, by: List[str]) -> Tuple[Any, ...]:
    return tuple(str(item.get(name) or "").strip().casefold() for name in by)


_NUMERIC_SORT_RE = re.compile(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _sort_key(item: Item, by: str):
    value = item.get(by)
    if value is None:
        return (1, 1, "")
    if isinstance(value, bool):
        return (0, 1, str(value))
    if isinstance(value, (int, float)):
        try:
            return (0, 0, Decimal(str(value)))
        except InvalidOperation:
            return (0, 1, str(value))
    if isinstance(value, str):
        text = value.strip()
        if _NUMERIC_SORT_RE.fullmatch(text):
            try:
                return (0, 0, Decimal(text))
            except InvalidOperation:
                pass
    return (0, 1, str(value))


def _merge_indexed(then_items: List[Tuple[int, Item]], else_items: List[Tuple[int, Item]]) -> List[Tuple[int, Item]]:
    merged = then_items + else_items
    merged.sort(key=lambda pair: pair[0])
    return merged


AI_DEFAULT_INSTRUCTION = "Summarise each item and score its relevance."


def _run_steps(
    steps: List[Step],
    indexed_items: List[Tuple[int, Item]],
    inputs: Dict[str, Any],
    *,
    analyzer: Optional[Callable[[Item, Dict[str, Any]], Dict[str, Any]]] = None,
    warnings: Optional[List[str]] = None,
    stats: Optional[List[Dict[str, Any]]] = None,
) -> List[Tuple[int, Item]]:
    warnings = warnings if warnings is not None else []
    stats = stats if stats is not None else []
    current = indexed_items
    for step in steps:
        started = time.monotonic()
        input_count = len(current)
        record: Dict[str, Any] = {
            "id": step.id,
            "type": step.type,
            "in": input_count,
        }
        try:
            if step.type == "filter":
                when = step.option("when")
                kept = []
                skipped = 0
                for index, item in current:
                    if _condition(inputs, when, item):
                        kept.append((index, item))
                    else:
                        skipped += 1
                current = kept
                record.update({"out": len(current), "skipped": skipped})
            elif step.type == "set":
                fields = step.option("fields") or {}
                for _, item in current:
                    for key, template in fields.items():
                        value = _render(inputs, str(template), item)
                        if key in CORE_FIELDS:
                            setattr(item, key, value)
                        else:
                            item.fields[key] = value
                record["out"] = len(current)
            elif step.type == "dedupe":
                by = step.option("by") or ["url", "title"]
                seen = set()
                kept = []
                duplicates = 0
                for index, item in current:
                    key = _dedupe_key(item, by)
                    if key in seen:
                        duplicates += 1
                        continue
                    seen.add(key)
                    kept.append((index, item))
                current = kept
                record.update({"out": len(current), "duplicates": duplicates, "by": by})
            elif step.type == "sort":
                by = step.option("by")
                order = str(step.option("order", "desc")).lower()
                current = sorted(
                    current,
                    key=lambda pair: _sort_key(pair[1], by),
                    reverse=order == "desc",
                )
                record.update({"out": len(current), "by": by, "order": order})
            elif step.type == "limit":
                maximum = _render(inputs, step.option("max"), Item())
                limit = max(0, min(as_number(maximum), MAX_ITEMS))
                current = current[:limit]
                record.update({"out": len(current), "max": limit, "truncated": input_count - len(current)})
            elif step.type == "condition":
                when = step.option("when")
                yes: List[Tuple[int, Item]] = []
                no: List[Tuple[int, Item]] = []
                for index, item in current:
                    (yes if _condition(inputs, when, item) else no).append((index, item))
                then_stats: List[Dict[str, Any]] = []
                else_stats: List[Dict[str, Any]] = []
                yes_out = _run_steps(
                    step.then, yes, inputs,
                    analyzer=analyzer, warnings=warnings, stats=then_stats,
                )
                no_out = _run_steps(
                    step.else_, no, inputs,
                    analyzer=analyzer, warnings=warnings, stats=else_stats,
                )
                current = _merge_indexed(yes_out, no_out)
                record.update(
                    {
                        "out": len(current),
                        "yes": len(yes),
                        "no": len(no),
                        "then": then_stats,
                        "else": else_stats,
                    }
                )
            elif step.type == "ai":
                options = {
                    "instruction": step.option("instruction") or AI_DEFAULT_INSTRUCTION,
                    "model": step.option("model"),
                    "keep_unrelated": bool(step.option("keep_unrelated", True)),
                }
                if analyzer is None:
                    if "AI step skipped" not in warnings:
                        warnings.append("AI step skipped: no model provider configured.")
                    record.update({"out": len(current), "skipped_ai": True})
                else:
                    kept = []
                    failed = 0
                    irrelevant = 0
                    for index, item in current:
                        try:
                            analysis = analyzer(item, options) or {}
                        except Exception as exc:
                            failed += 1
                            warnings.append(
                                f"AI step {step.id}: {public_error(exc, default='the analysis step failed.')}"
                            )
                            kept.append((index, item))
                            continue
                        item.metadata["analysis"] = analysis
                        if not options["keep_unrelated"] and not analysis.get("relevant", True):
                            irrelevant += 1
                            continue
                        kept.append((index, item))
                    current = kept
                    record.update(
                        {
                            "out": len(current),
                            "failed": failed,
                            "irrelevant": irrelevant,
                            "model": options.get("model"),
                        }
                    )
            elif step.type == "python":
                code = step.option("code") or ""
                kept = []
                failed = 0
                dropped = 0
                for index, item in current:
                    try:
                        result = run_python_step(code, item.to_mapping(), inputs)
                    except SandboxError as exc:
                        failed += 1
                        warnings.append(f"Python step {step.id}: {exc}")
                        kept.append((index, item))
                        continue
                    if result is None:
                        dropped += 1
                        continue
                    if not isinstance(result, dict):
                        failed += 1
                        warnings.append(f"Python step {step.id} must return a dict or None.")
                        kept.append((index, item))
                        continue
                    updated = Item.from_mapping(result)
                    # Keep stable lineage even if the step did not echo it.
                    updated.metadata = {**item.metadata, **updated.metadata}
                    if not updated.source:
                        updated.source = item.source
                    kept.append((index, updated))
                current = kept
                record.update({"out": len(current), "failed": failed, "dropped": dropped})
            record["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
            record["samples"] = _samples([item for _, item in current])
        except SandboxError as exc:
            record["duration_ms"] = round((time.monotonic() - started) * 1000, 2)
            record["error"] = str(exc)
            stats.append(record)
            raise WorkflowError([f"Step {step.id}: {exc}"]) from exc
        stats.append(record)
    return current


def run_workflow(
    workflow: Workflow,
    items: Iterable[Item],
    inputs: Optional[Dict[str, Any]] = None,
    *,
    analyzer: Optional[Callable[[Item, Dict[str, Any]], Dict[str, Any]]] = None,
) -> WorkflowResult:
    effective_inputs = {**workflow.inputs, **(inputs or {})}
    indexed = [(index, copy.deepcopy(item)) for index, item in enumerate(list(items))]
    warnings: List[str] = []
    stats: List[Dict[str, Any]] = []
    output = _run_steps(
        workflow.steps, indexed, effective_inputs,
        analyzer=analyzer, warnings=warnings, stats=stats,
    )
    return WorkflowResult(
        items=[item for _, item in output],
        steps=stats,
        warnings=warnings,
        inputs=effective_inputs,
    )


def preview_workflow(
    workflow: Workflow,
    items: Iterable[Item],
    inputs: Optional[Dict[str, Any]] = None,
    *,
    analyzer: Optional[Callable[[Item, Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    result = run_workflow(workflow, items, inputs, analyzer=analyzer)
    final = [item for item in result.items]
    return {
        "ok": True,
        "count": len(final),
        "items": [item.to_public() for item in final],
        "steps": result.steps,
        "warnings": result.warnings,
        "inputs": result.inputs,
        "delivery_preview": {
            "event": "job.items",
            "count": len(final),
            "items": [item.to_delivery() for item in final[:10]],
        },
    }
