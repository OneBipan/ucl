"""Validate a campaign card against schema/card.schema.json (stdlib only; uses jsonschema when installed).

Two views of one schema file:
  p1  draft v0 + proposal P1 (every property; the default)
  v0  draft v0 only: properties marked "x-proposed" and enum values listed in "x-proposed-enum" are removed, so a
      card that uses a P1 field fails with "additional property" / "not in enum".
"""
import copy
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "schema", "card.schema.json")


def load_schema(view="p1"):
    with open(SCHEMA_PATH) as f:
        s = json.load(f)
    if view == "p1":
        return s
    if view != "v0":
        raise ValueError(f"unknown schema view {view!r} (v0 | p1)")
    s = copy.deepcopy(s)

    def strip(node):
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                for k in [k for k, v in props.items() if isinstance(v, dict) and v.get("x-proposed")]:
                    del props[k]
            if "x-proposed-enum" in node and "enum" in node:
                node["enum"] = [e for e in node["enum"] if e not in node["x-proposed-enum"]]
            for v in node.values():
                strip(v)
        elif isinstance(node, list):
            for v in node:
                strip(v)
    strip(s)
    return s


def _resolve(schema, root):
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/"), ref
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        schema = {**node, **{k: v for k, v in schema.items() if k != "$ref"}}
    return schema


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def _mini(v, schema, root, path, errs):
    """Subset of JSON Schema used by card.schema.json: type, enum, required, properties, additionalProperties,
    items, minimum, pattern, $ref."""
    import re
    schema = _resolve(schema, root)
    if "type" in schema:
        ts = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(v, t) for t in ts):
            errs.append(f"{path or '/'}: expected {'|'.join(ts)}, got {type(v).__name__}")
            return
    if "enum" in schema and v not in schema["enum"]:
        errs.append(f"{path or '/'}: {v!r} not in enum {schema['enum']}")
    if isinstance(v, dict):
        for k in schema.get("required", []):
            if k not in v:
                errs.append(f"{path}/{k}: required")
        props = schema.get("properties", {})
        addl = schema.get("additionalProperties", True)
        for k, sub in v.items():
            if k in props:
                _mini(sub, props[k], root, f"{path}/{k}", errs)
            elif addl is False:
                errs.append(f"{path}/{k}: additional property not allowed")
            elif isinstance(addl, dict):
                _mini(sub, addl, root, f"{path}/{k}", errs)
    if isinstance(v, list) and "items" in schema:
        for i, sub in enumerate(v):
            _mini(sub, schema["items"], root, f"{path}[{i}]", errs)
    if "minimum" in schema and isinstance(v, (int, float)) and not isinstance(v, bool) and v < schema["minimum"]:
        errs.append(f"{path}: {v} < minimum {schema['minimum']}")
    if "pattern" in schema and isinstance(v, str) and not re.search(schema["pattern"], v):
        errs.append(f"{path}: {v!r} does not match {schema['pattern']}")


def validate(card, view="p1", use_jsonschema=None):
    """Return a list of error strings ([] = valid)."""
    schema = load_schema(view)
    if use_jsonschema is None:
        try:
            import jsonschema  # noqa: F401
            use_jsonschema = True
        except ImportError:
            use_jsonschema = False
    if use_jsonschema:
        import jsonschema
        v = jsonschema.Draft202012Validator(schema)
        return sorted(f"{'/'.join(map(str, e.absolute_path)) or '/'}: {e.message}" for e in v.iter_errors(card))
    errs = []
    _mini(card, schema, schema, "", errs)
    return errs


def to_v0(card):
    """Down-convert a P1 card to draft v0: drop P1 fields (their content is summarised into notes)."""
    s = load_schema("v0")
    out, dropped = {}, []

    def walk(src, sch, dst, path):
        sch = _resolve(sch, s)
        props = sch.get("properties", {})
        for k, v in src.items():
            if k not in props:
                dropped.append(f"{path}{k}")
                continue
            sub = _resolve(props[k], s)
            if isinstance(v, dict) and sub.get("properties"):
                dst[k] = {}
                walk(v, sub, dst[k], f"{path}{k}.")
            elif "enum" in sub and v not in sub["enum"]:
                dropped.append(f"{path}{k}={v}")
            else:
                dst[k] = v
    walk(card, s, out, "")
    if dropped:
        out["notes"] = ((card.get("notes") or "") + " | P1 fields not expressible in v0: " + ", ".join(dropped)).strip(" |")
    return out


if __name__ == "__main__":
    import sys
    view = "p1"
    args = sys.argv[1:]
    if args and args[0] in ("--v0", "--p1"):
        view, args = args[0][2:], args[1:]
    bad = 0
    for p in args:
        with open(p) as f:
            e = validate(json.load(f), view)
        print(("OK   " if not e else "FAIL ") + p)
        for x in e:
            print("     " + x)
        bad += bool(e)
    sys.exit(1 if bad else 0)
