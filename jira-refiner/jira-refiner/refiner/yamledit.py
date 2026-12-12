"""Change values in a YAML file without touching anything else: comments, spacing and order stay as they are.

People read rules.yaml and jira_fields.yaml, and the comments next to each setting are how they learn what it does,
so the bootstrap must never rewrite those files wholesale. Instead it finds the exact characters of one value and
replaces only those. After every change the file is read back and the value checked, so a change can never quietly
land somewhere else or break the file.

Only single values (text, numbers, true/false) and one-line lists like [a, b] can be set. A setting must already
exist in the file; this never adds new settings.
"""
import json
import re

import yaml

_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_ .\-/]*")


class EditError(Exception):
    """A value could not be set. The message says which setting and why."""


def render(value):
    """A value written the way YAML reads it back exactly. Text is quoted only when it has to be."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if value is None:
        return '""'
    if isinstance(value, str):
        if _PLAIN.fullmatch(value) and not value.endswith(" ") and yaml.safe_load(value) == value:
            return value
        return json.dumps(value, ensure_ascii=False)            # double-quoted JSON text is valid YAML text
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(render(item) for item in value) + "]"
    raise EditError(f"cannot write a value of type {type(value).__name__}")


def get_value(text, path):
    """The value at a dotted path such as 'workbook.jira_base_url', or raise KeyError."""
    current = yaml.safe_load(text)
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            raise KeyError(path)
        current = current[part]
    return current


def _value_node(text, path):
    node = yaml.compose(text)
    for part in path.split("."):
        if not isinstance(node, yaml.MappingNode):
            raise EditError(f"'{path}' is not a setting in this file.")
        for key_node, value_node in node.value:
            if key_node.value == part:
                node = value_node
                break
        else:
            raise EditError(f"'{path}' is not in this file, so it cannot be set. (The bootstrap never adds settings.)")
    return node


def _same(found, wanted):
    if isinstance(wanted, (list, tuple)):
        return list(found or []) == list(wanted)
    if wanted is None:
        return found in ("", None)
    return found == wanted


def _keep_comment_column(text, start, end, rendered):
    """Put `rendered` in place of text[start:end]. If a comment follows on the same line, keep it in the same
    column (at least two spaces after the value), so the file still lines up."""
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    rest = text[end:line_end]
    stripped = rest.lstrip(" ")
    if stripped.startswith("#"):
        column = end + (len(rest) - len(stripped)) - (text.rfind("\n", 0, start) + 1)     # where the comment starts now
        value_column = start - (text.rfind("\n", 0, start) + 1)
        spaces = max(2, column - value_column - len(rendered))
        return text[:start] + rendered + " " * spaces + stripped + text[line_end:]
    return text[:start] + rendered + text[end:]


def set_value(text, path, value):
    """Return (new text, changed). Replaces only the characters of the value at `path`."""
    try:
        current = get_value(text, path)
    except KeyError:
        current = object()
    if _same(current, value):
        return text, False
    node = _value_node(text, path)
    if isinstance(node, yaml.SequenceNode) and not node.flow_style:
        raise EditError(f"'{path}' is a multi-line list. Change it by hand in the file.")
    if isinstance(node, yaml.MappingNode):
        raise EditError(f"'{path}' is a group of settings, not a single value.")
    new_text = _keep_comment_column(text, node.start_mark.index, node.end_mark.index, render(value))
    try:
        read_back = get_value(new_text, path)
    except (yaml.YAMLError, KeyError) as err:
        raise EditError(f"setting '{path}' would break the file ({err}). Nothing was changed.")
    if not _same(read_back, value):
        raise EditError(f"setting '{path}' did not read back as {value!r}. Nothing was changed.")
    return new_text, True


# ---------------------------------------------------------------------------------------------------
# Templates: files with REPLACE_ tokens (the Harness pipeline and trigger)
# ---------------------------------------------------------------------------------------------------

TOKEN = re.compile(r"REPLACE_[A-Z0-9_]+")


def _code_part(line):
    """The part of a line before a comment. A '#' inside quotes is not a comment."""
    quote = None
    for index, char in enumerate(line):
        if char in "'\"" and quote in (None, char):
            quote = None if quote else char
        elif char == "#" and quote is None and (index == 0 or line[index - 1] in " \t"):
            return line[:index], line[index:]
    return line, ""


def fill_template(text, answers):
    """Put answers in place of REPLACE_ tokens. Returns (filled text, tokens still unanswered, in order of first use).

    How an answer goes in depends on where its token is:
      * alone on a line:           the answer's lines go there, at the same indentation (for commands)
      * as 'key: REPLACE_X' with a group or list answer:  the answer is written as an indented block under key
      * anywhere else:             the answer is put in place, as one line of text
    Tokens in comments are left alone. `answers` maps a token to its value, or to None when unanswered.
    """
    out, missing = [], []
    for line in text.splitlines():
        code, comment = _code_part(line)
        tokens = TOKEN.findall(code)
        if not tokens:
            out.append(line)
            continue
        indent = code[: len(code) - len(code.lstrip())]
        if code.strip() in answers and code.strip() == tokens[0] and isinstance(answers.get(tokens[0]), str):
            for answer_line in answers[tokens[0]].splitlines() or [""]:
                out.append((indent + answer_line).rstrip())
            continue
        block = re.fullmatch(r"(\s*)([^:]+):\s*(REPLACE_[A-Z0-9_]+)\s*", code)
        if block and isinstance(answers.get(block.group(3)), (dict, list)):
            dumped = yaml.safe_dump(answers[block.group(3)], default_flow_style=False, sort_keys=False).rstrip("\n")
            out.append(f"{block.group(1)}{block.group(2)}:{('  ' + comment) if comment else ''}")
            out.extend(f"{block.group(1)}  {answer_line}" for answer_line in dumped.splitlines())
            continue
        for token in tokens:
            value = answers.get(token)
            if value is None or isinstance(value, (dict, list)) or "\n" in str(value):
                if token not in missing:
                    missing.append(token)
                continue
            code = code.replace(token, str(value))
        out.append(code + comment)
    for line in out:
        for token in TOKEN.findall(_code_part(line)[0]):
            if token not in missing:
                missing.append(token)
    return "\n".join(out) + ("\n" if text.endswith("\n") else ""), missing
