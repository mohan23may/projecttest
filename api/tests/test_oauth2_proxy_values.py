"""oauth2-proxy routes (deploy/components/oauth2-proxy/values.yaml): which requests skip sign-in, and which are API routes.

oauth2-proxy reads `skip_auth_routes` as `METHOD=regex` or a bare regex (any method) and `api_routes` as regexes, each
matched against the request path with Go's regexp MatchString (unanchored unless the pattern anchors it), which is
Python's re.search for these patterns. The public planning page and its static assets skip sign-in; nothing else does.
"""
import ast
import os
import re

import yaml

VALUES = os.path.join(os.path.dirname(__file__), "..", "..", "deploy", "components", "oauth2-proxy", "values.yaml")


def _config_text() -> str:
    with open(VALUES) as f:
        doc = yaml.safe_load(f)
    found = []

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and "skip_auth_routes" in v:
            found.append(v)
    walk(doc)
    assert len(found) == 1, "one oauth2-proxy config string with skip_auth_routes"
    return found[0]


def _setting(text: str, key: str) -> list[str]:
    lines = [ln.strip() for ln in text.splitlines() if re.match(rf"\s*{key}\s*=", ln)]
    assert len(lines) == 1, f"{key} is set once"
    return ast.literal_eval(lines[0].split("=", 1)[1].strip())


def _rules():
    text = _config_text()
    skip = []
    for r in _setting(text, "skip_auth_routes"):
        method, _, pattern = r.partition("=") if re.match(r"^[A-Z]+=", r) else ("", "", r)
        skip.append((method or None, re.compile(pattern)))
    return skip, [re.compile(p) for p in _setting(text, "api_routes")]


def skipped(method: str, path: str) -> bool:
    skip, _ = _rules()
    return any((m is None or m == method) and p.search(path) for m, p in skip)


def is_api(path: str) -> bool:
    _, api = _rules()
    return any(p.search(path) for p in api)


def test_planning_page_and_static_assets_skip_sign_in():
    for path in ["/plan", "/plan/", "/_next/static/x.js"]:
        assert skipped("GET", path), path


def test_everything_else_needs_sign_in():
    for method, path in [("GET", "/projects"), ("GET", "/p/x"), ("GET", "/v1/projects"), ("GET", "/oauth2/x"),
                         ("POST", "/plan"), ("GET", "/planner"), ("GET", "/plan/x"), ("GET", "/")]:
        assert not skipped(method, path), (method, path)


def test_v1_is_an_api_route():
    assert is_api("/v1/") and is_api("/v1/projects")
    assert not is_api("/plan") and not is_api("/projects")
