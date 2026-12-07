"""YAML subset reader of prices.yaml: nested mappings, lists, inline lists, scalars."""
import re

KEY_RE = re.compile(r"^[\w.-]+:(\s|$)")


def read(path):
    """Return the content of a file, or ''."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _scalar(value):
    """Return a YAML scalar as a string, or a list for an inline [a, b]."""
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return [_scalar(item) for item in value[1:-1].split(",") if item.strip()]
    if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _block(lines, i, indent):
    """Parse the block of lines starting at i with this indent; return (value, next index)."""
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        items = []
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("-"):
            rest = lines[i][1][1:].strip()
            if KEY_RE.match(rest):  # "- key: value": a mapping whose first key is on the dash line
                lines[i] = (indent + 2, rest)
                value, i = _block(lines, i, indent + 2)
            else:
                value, i = _scalar(rest), i + 1
            items.append(value)
        return items, i
    mapping = {}
    while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
        key, _, value = lines[i][1].partition(":")
        key, value, i = key.strip(), value.strip(), i + 1
        child = i < len(lines) and (lines[i][0] > indent or (lines[i][0] == indent and lines[i][1].startswith("- ")))
        if child and not value and (KEY_RE.match(lines[i][1]) or lines[i][1].startswith("-")):
            mapping[key], i = _block(lines, i, lines[i][0])
            continue
        parts = [value]
        while i < len(lines) and lines[i][0] > indent:  # over-indented lines continue the value
            parts.append(lines[i][1])
            i += 1
        mapping[key] = _scalar(" ".join(p for p in parts if p))
    return mapping, i


def parse_yaml(text):
    """Parse the YAML subset: nested mappings, lists, inline lists, scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    return _block(lines, 0, lines[0][0])[0] if lines else {}
