"""Sandboxed Jinja expressions and Python steps for Wraith workflows."""

from __future__ import annotations

import ast
import datetime
import json
import math
import os
import re
import subprocess
import sys
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urljoin as _urljoin

from jinja2 import TemplateSyntaxError, nodes
from jinja2.exceptions import SecurityError, UndefinedError
from jinja2.runtime import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment

MAX_TEMPLATE_CHARS = 20000
MAX_RENDER_CHARS = 200000
MAX_PYTHON_CHARS = 20000
MAX_PYTHON_SECONDS = 2.0

SAFE_BUILTINS = {
    "len": len,
    "str": str,
    "isinstance": isinstance,
    "type": type,
    "hasattr": hasattr,
    "int": int,
    "float": float,
    "bool": bool,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "range": range,
    "enumerate": enumerate,
    "zip": zip,
    "min": min,
    "max": max,
    "sum": sum,
    "sorted": sorted,
    "any": any,
    "all": all,
    "abs": abs,
    "round": round,
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
}
FORBIDDEN_NAMES = {
    "__import__",
    "open",
    "eval",
    "exec",
    "compile",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "input",
    "help",
    "breakpoint",
}


class SandboxError(ValueError):
    """Raised when a template or Python step is unsafe or invalid."""


def _contains(value: Any, needle: Any) -> bool:
    return str(needle or "").casefold() in str(value or "").casefold()


def _startswith(value: Any, prefix: Any) -> bool:
    return str(value or "").startswith(str(prefix or ""))


def _endswith(value: Any, suffix: Any) -> bool:
    return str(value or "").endswith(str(suffix or ""))


def _regex_search(value: Any, pattern: str, group: Any = 0) -> str:
    match = re.search(pattern, str(value or ""))
    if not match:
        return ""
    try:
        return match.group(int(group))
    except (IndexError, ValueError):
        return ""


def _regex_replace(value: Any, pattern: str, replacement: str = "") -> str:
    return re.sub(pattern, replacement, str(value or ""))


def _date(value: Any, fmt: str = "%Y-%m-%d") -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    for parser in (
        lambda v: datetime.datetime.fromisoformat(v.replace("Z", "+00:00")),
        lambda v: datetime.datetime.strptime(v, "%Y-%m-%d"),
        lambda v: datetime.datetime.strptime(v, "%d/%m/%Y"),
        lambda v: datetime.datetime.strptime(v, "%d-%m-%Y"),
    ):
        try:
            return parser(text).strftime(fmt)
        except (ValueError, TypeError):
            continue
    return text


def _jinja_env() -> SandboxedEnvironment:
    env = SandboxedEnvironment(autoescape=False, undefined=StrictUndefined)
    env.filters.update(
        {
            "contains": _contains,
            "startswith": _startswith,
            "endswith": _endswith,
            "regex_search": _regex_search,
            "regex_replace": _regex_replace,
            "date": _date,
            "urljoin": lambda base, target: _urljoin(str(base or ""), str(target or "")),
        }
    )
    env.globals.update({"urljoin": lambda base, target: _urljoin(str(base or ""), str(target or ""))})
    return env


def _check_jinja_ast(node, label: str) -> None:
    """Reject dunder access and template constructs we never need."""
    if node is None:
        return
    if isinstance(node, nodes.Getattr) and str(node.attr).startswith("__"):
        raise SandboxError(f"{label}: unsafe attribute access {node.attr!r}.")
    if isinstance(node, nodes.Name) and str(node.name).startswith("__"):
        raise SandboxError(f"{label}: unsafe name {node.name!r}.")
    if isinstance(node, (nodes.Import, nodes.FromImport, nodes.Include, nodes.Extends)):
        raise SandboxError(f"{label}: includes/imports are not allowed in workflow expressions.")
    for child in node.iter_child_nodes():
        _check_jinja_ast(child, label)


JINJA = _jinja_env()


def validate_template(template: Any, label: str) -> None:
    if not isinstance(template, str):
        raise SandboxError(f"{label} must be a string.")
    if len(template) > MAX_TEMPLATE_CHARS:
        raise SandboxError(f"{label} is longer than {MAX_TEMPLATE_CHARS} characters.")
    try:
        tree = JINJA.parse(template)
    except TemplateSyntaxError as exc:
        raise SandboxError(f"{label}: line {exc.lineno}: {exc.message}") from exc
    _check_jinja_ast(tree, label)


def render_template(template: str, item: Any, inputs: Dict[str, Any]) -> str:
    validate_template(template, "template")
    try:
        rendered = JINJA.from_string(template).render(item=item, inputs=inputs or {})
    except SecurityError as exc:
        raise SandboxError(f"Unsafe template access: {exc}") from exc
    except UndefinedError as exc:
        raise SandboxError(f"Template referenced an undefined value: {exc}") from exc
    if len(rendered) > MAX_RENDER_CHARS:
        raise SandboxError(f"Rendered value exceeds {MAX_RENDER_CHARS} characters.")
    return rendered


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().casefold()
    if text in ("true", "yes", "1", "on"):
        return True
    if text in ("false", "no", "0", "off", "", "none", "null"):
        return False
    return bool(text)


def as_number(value: Any) -> int:
    text = str(value or "").strip()
    try:
        return int(float(text))
    except (TypeError, ValueError) as exc:
        raise SandboxError(f"Expected a number, got {value!r}.") from exc


_PYTHON_ALLOWED_ROOTS = frozenset(SAFE_BUILTINS) | {"re", "json", "math", "datetime", "transform"}


class _SafetyVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.bound: set = set()
        self.loaded: list = []

    def _bind_arg(self, arg: ast.arg) -> None:
        self.bound.add(arg.arg)

    def visit_arg(self, node: ast.arg) -> None:
        self._bind_arg(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.bound.add(node.name)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.bound.add(node.name)
        self.generic_visit(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.bound.add(node.name)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in FORBIDDEN_NAMES:
            raise SandboxError(f"Unsafe name: {node.id}.")
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bound.add(node.id)
        else:
            self.loaded.append((node.id, getattr(node, "lineno", 0)))

    def generic_visit(self, node):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)):
            raise SandboxError(f"Unsafe Python construct: {type(node).__name__}.")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise SandboxError("Dunder attribute access is not allowed.")
        super().generic_visit(node)

    def check_names(self) -> None:
        for name, lineno in self.loaded:
            if name not in self.bound and name not in _PYTHON_ALLOWED_ROOTS:
                allowed = ", ".join(sorted(set(SAFE_BUILTINS)))
                raise SandboxError(
                    f"Unsupported name {name!r} on line {lineno}. "
                    f"Allowed builtins/helpers: {allowed}, re, json, math, datetime."
                )


def compile_python(code: str) -> Any:
    if not isinstance(code, str) or not code.strip():
        raise SandboxError("Python step code is empty.")
    if len(code) > MAX_PYTHON_CHARS:
        raise SandboxError(f"Python step is longer than {MAX_PYTHON_CHARS} characters.")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise SandboxError(f"Python step line {exc.lineno}: {exc.msg}") from exc
    visitor = _SafetyVisitor()
    visitor.visit(tree)
    visitor.check_names()
    return compile(tree, "<wraith-python-step>", "exec")


def _execute_python_step(code: str, item: Any, inputs: Dict[str, Any]) -> Any:
    """Execute a validated Python step in the current process (no timeout guard)."""
    compiled = compile_python(code)
    namespace: Dict[str, Any] = {
        "__builtins__": dict(SAFE_BUILTINS),
        "re": re,
        "json": json,
        "math": math,
        "datetime": datetime,
    }
    try:
        exec(compiled, namespace, namespace)  # noqa: S102 - AST-validated sandbox
        transform = namespace.get("transform")
        if not callable(transform):
            raise SandboxError("Python step must define transform(item, ctx).")
        return transform(item, {"inputs": inputs or {}})
    except SandboxError:
        raise
    except Exception as exc:
        raise SandboxError(f"{type(exc).__name__}: {exc}") from exc


def _run_child() -> int:
    """Subprocess entry point used by :func:`run_python_step`."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        result = _execute_python_step(
            str(payload.get("code") or ""),
            payload.get("item"),
            payload.get("inputs") or {},
        )
        response = {"ok": True, "result": result}
    except SandboxError as exc:
        response = {"ok": False, "error": str(exc)}
    except Exception:
        response = {"ok": False, "error": "Python step failed."}
    sys.stdout.write(json.dumps(response, ensure_ascii=False, default=str))
    return 0


def run_python_step(code: str, item: Any, inputs: Dict[str, Any]) -> Any:
    """Run a Python step in an isolated child process with a hard timeout."""
    compile_python(code)
    payload = json.dumps(
        {"code": code, "item": item, "inputs": inputs or {}},
        ensure_ascii=False,
        default=str,
    )
    core_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.copy()
    pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = core_root + (os.pathsep + pythonpath if pythonpath else "")
    runner = "from wraith_core.sandbox import _run_child; raise SystemExit(_run_child())"
    try:
        completed = subprocess.run(
            [sys.executable, "-c", runner],
            input=payload,
            text=True,
            capture_output=True,
            timeout=MAX_PYTHON_SECONDS,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxError("Python step exceeded its time limit.") from exc
    if completed.returncode != 0:
        raise SandboxError("Python step could not be executed.")
    try:
        body = json.loads(completed.stdout or "{}")
    except (TypeError, ValueError) as exc:
        raise SandboxError("Python step returned an invalid result.") from exc
    if not isinstance(body, dict) or not body.get("ok"):
        error = body.get("error") if isinstance(body, dict) else None
        raise SandboxError(str(error or "Python step failed."))
    return body.get("result")
