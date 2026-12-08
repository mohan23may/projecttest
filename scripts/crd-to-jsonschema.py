#!/usr/bin/env python3
"""Converts CustomResourceDefinitions into JSON schemas for kubeconform (scripts/validate-deploy.sh).

Usage: crd-to-jsonschema.py OUT_DIR CRD_FILE...
Writes OUT_DIR/<kind>_<version>.json (lower case, kubeconform's {{.ResourceKind}}_{{.ResourceAPIVersion}} naming).
Objects that declare properties and do not preserve unknown fields get additionalProperties: false, so -strict
catches misspelt fields in custom resources the same way it does for built-in kinds.
"""
import json
import pathlib
import sys

import yaml


def strict(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object" and "properties" in schema \
                and not schema.get("x-kubernetes-preserve-unknown-fields") and "additionalProperties" not in schema:
            schema["additionalProperties"] = False
        for value in schema.values():
            strict(value)
    elif isinstance(schema, list):
        for value in schema:
            strict(value)
    return schema


def main(out_dir, files):
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = 0
    for f in files:
        for doc in yaml.safe_load_all(open(f)):
            if not isinstance(doc, dict) or doc.get("kind") != "CustomResourceDefinition":
                continue
            kind = doc["spec"]["names"]["kind"].lower()
            for version in doc["spec"]["versions"]:
                schema = (version.get("schema") or {}).get("openAPIV3Schema")
                if not schema:
                    continue
                schema = strict(schema)
                # apiVersion and kind are always allowed even when a CRD schema omits them.
                schema.setdefault("properties", {}).setdefault("apiVersion", {"type": "string"})
                schema["properties"].setdefault("kind", {"type": "string"})
                schema["properties"].setdefault("metadata", {"type": "object"})
                (out / f"{kind}_{version['name']}.json").write_text(json.dumps(schema))
                written += 1
    print(f"crd-to-jsonschema: {written} schemas in {out}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
