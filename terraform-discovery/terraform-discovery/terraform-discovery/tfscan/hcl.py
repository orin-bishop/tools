"""Small HCL2 reader: enough structure to pull blocks and attributes out of Terraform files.

This is deliberately not a full HCL implementation. It tokenizes (comments, quoted strings with
interpolation, heredocs) and builds blocks and attributes. Expressions are kept as token lists;
only plain string literals and flat objects are evaluated. Anything else is exposed as raw text so
callers can flag it as dynamic instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


class HclError(Exception):
    def __init__(self, msg: str, line: int):
        super().__init__(f"line {line}: {msg}")
        self.msg = msg
        self.line = line


@dataclass
class Tok:
    kind: str  # IDENT STRING NUMBER PUNCT NL EOF
    text: str
    line: int
    start: int = 0
    end: int = 0
    dynamic: bool = False  # STRING containing ${...} or %{...}


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_NUMBER = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_HEREDOC = re.compile(r"<<(-?)([A-Za-z_][A-Za-z0-9_]*)[ \t]*\r?\n")
_TWO_CHAR = ("==", "!=", "<=", ">=", "&&", "||", "=>")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
_OPEN = {"(", "[", "{"}
_CLOSE = {")", "]", "}"}


def _skip_template(src: str, j: int, line: int) -> tuple[int, int]:
    """src[j:j+2] is '${' or '%{'. Return (index just after the matching '}', newlines consumed)."""
    depth = 1
    j += 2
    nl = 0
    n = len(src)
    while j < n and depth:
        ch = src[j]
        if ch == '"':
            _, _, j, k = _read_string(src, j, line + nl)
            nl += k
            continue
        if ch == "\n":
            nl += 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        j += 1
    if depth:
        raise HclError("unterminated interpolation", line)
    return j, nl


def _read_string(src: str, i: int, line: int) -> tuple[str, bool, int, int]:
    """Read a quoted string starting at src[i] == '"'. Returns (text, dynamic, end, newlines)."""
    j = i + 1
    n = len(src)
    out: list[str] = []
    dynamic = False
    nl = 0
    while j < n:
        ch = src[j]
        if ch == '"':
            return "".join(out), dynamic, j + 1, nl
        if ch == "\n":
            raise HclError("unterminated string", line + nl)
        if ch == "\\":
            nxt = src[j + 1] if j + 1 < n else ""
            if nxt in _ESCAPES:
                out.append(_ESCAPES[nxt])
                j += 2
            elif nxt in ("u", "U"):
                width = 4 if nxt == "u" else 8
                try:
                    out.append(chr(int(src[j + 2 : j + 2 + width], 16)))
                    j += 2 + width
                except (ValueError, OverflowError):
                    out.append(src[j : j + 2])
                    j += 2
            else:
                out.append(src[j : j + 2])
                j += 2
            continue
        if src.startswith(("$${", "%%{"), j):  # escaped template start -> literal
            out.append(ch + "{")
            j += 3
            continue
        if src.startswith(("${", "%{"), j):
            end, k = _skip_template(src, j, line + nl)
            out.append(src[j:end])
            nl += k
            j = end
            dynamic = True
            continue
        out.append(ch)
        j += 1
    raise HclError("unterminated string", line + nl)


def tokenize(src: str) -> list[Tok]:
    toks: list[Tok] = []
    i, n, line = 0, len(src), 1
    while i < n:
        c = src[i]
        if c == "\n":
            toks.append(Tok("NL", "\n", line, i, i + 1))
            line += 1
            i += 1
            continue
        if c in " \t\r﻿":
            i += 1
            continue
        if c == "#" or src.startswith("//", i):
            while i < n and src[i] != "\n":
                i += 1
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise HclError("unterminated comment", line)
            line += src.count("\n", i, j)
            i = j + 2
            continue
        if c == '"':
            text, dyn, j, nl = _read_string(src, i, line)
            toks.append(Tok("STRING", text, line, i, j, dyn))
            line += nl
            i = j
            continue
        if c == "<":
            m = _HEREDOC.match(src, i)
            if m:
                marker = m.group(2)
                pos = m.end()
                body: list[str] = []
                while True:
                    if pos >= n:
                        raise HclError("unterminated heredoc", line)
                    eol = src.find("\n", pos)
                    if eol < 0:
                        eol = n
                    ln = src[pos:eol].rstrip("\r")
                    if ln.strip() == marker:
                        break
                    body.append(ln)
                    pos = eol + 1
                text = "\n".join(body)
                dyn = "${" in text.replace("$${", "") or "%{" in text.replace("%%{", "")
                toks.append(Tok("STRING", text, line, i, eol, dyn))
                line += src.count("\n", i, eol)
                i = eol
                continue
        if c.isdigit():
            m = _NUMBER.match(src, i)
            toks.append(Tok("NUMBER", m.group(), line, i, m.end()))
            i = m.end()
            continue
        if c.isalpha() or c == "_":
            m = _IDENT.match(src, i)
            toks.append(Tok("IDENT", m.group(), line, i, m.end()))
            i = m.end()
            continue
        if src.startswith("...", i):
            toks.append(Tok("PUNCT", "...", line, i, i + 3))
            i += 3
            continue
        if src[i : i + 2] in _TWO_CHAR:
            toks.append(Tok("PUNCT", src[i : i + 2], line, i, i + 2))
            i += 2
            continue
        toks.append(Tok("PUNCT", c, line, i, i + 1))
        i += 1
    toks.append(Tok("EOF", "", line, n, n))
    return toks


@dataclass
class Attr:
    name: str
    line: int
    toks: list[Tok]
    src: str

    @property
    def raw(self) -> str:
        if not self.toks:
            return ""
        return self.src[self.toks[0].start : self.toks[-1].end].strip()

    @property
    def literal(self) -> str | None:
        """The string value if this is a single plain quoted string, else None."""
        if len(self.toks) == 1 and self.toks[0].kind == "STRING" and not self.toks[0].dynamic:
            return self.toks[0].text
        return None


@dataclass
class Block:
    type: str = ""
    labels: list[str] = field(default_factory=list)
    line: int = 1
    attrs: dict[str, Attr] = field(default_factory=dict)
    blocks: list["Block"] = field(default_factory=list)


def object_entries(attr: Attr) -> dict[str, Attr] | None:
    """Evaluate a flat object expression `{ a = "x", b = "y" }` into {key: Attr}. None if not an object."""
    t = attr.toks
    if len(t) < 2 or not (t[0].kind == "PUNCT" and t[0].text == "{" and t[-1].kind == "PUNCT" and t[-1].text == "}"):
        return None
    entries: dict[str, Attr] = {}
    groups: list[list[Tok]] = [[]]
    depth = 0
    for tok in t[1:-1]:
        if tok.kind == "PUNCT" and tok.text in _OPEN:
            depth += 1
        elif tok.kind == "PUNCT" and tok.text in _CLOSE:
            depth -= 1
        if depth == 0 and (tok.kind == "NL" or (tok.kind == "PUNCT" and tok.text == ",")):
            groups.append([])
            continue
        groups[-1].append(tok)
    for g in groups:
        if len(g) >= 3 and g[0].kind in ("IDENT", "STRING") and g[1].kind == "PUNCT" and g[1].text in ("=", ":"):
            entries[g[0].text] = Attr(g[0].text, g[0].line, g[2:], attr.src)
    return entries


class _Parser:
    def __init__(self, src: str):
        self.src = src
        self.toks = tokenize(src)
        self.p = 0

    def peek(self) -> Tok:
        return self.toks[self.p]

    def _skip_nl(self) -> None:
        while self.peek().kind == "NL":
            self.p += 1

    def _is(self, text: str) -> bool:
        t = self.peek()
        return t.kind == "PUNCT" and t.text == text

    def _expr_tokens(self) -> list[Tok]:
        out: list[Tok] = []
        depth = 0
        while True:
            t = self.peek()
            if t.kind == "EOF":
                if depth:
                    raise HclError("unbalanced brackets in expression", t.line)
                break
            if depth == 0 and (t.kind == "NL" or (t.kind == "PUNCT" and t.text == "}")):
                break
            if t.kind == "PUNCT" and t.text in _OPEN:
                depth += 1
            elif t.kind == "PUNCT" and t.text in _CLOSE:
                depth -= 1
            out.append(t)
            self.p += 1
        return out

    def body(self, top: bool) -> Block:
        blk = Block()
        while True:
            self._skip_nl()
            t = self.peek()
            if t.kind == "EOF":
                if top:
                    return blk
                raise HclError("unexpected end of file (missing '}')", t.line)
            if self._is("}"):
                if top:
                    raise HclError("unexpected '}'", t.line)
                return blk
            if t.kind != "IDENT":
                raise HclError(f"unexpected {t.text!r}", t.line)
            self.p += 1
            if self._is("="):
                self.p += 1
                toks = self._expr_tokens()
                blk.attrs[t.text] = Attr(t.text, t.line, toks, self.src)
                continue
            labels: list[str] = []
            while self.peek().kind in ("STRING", "IDENT"):
                labels.append(self.peek().text)
                self.p += 1
            if not self._is("{"):
                raise HclError(f"expected '{{' or '=' after {t.text!r}", self.peek().line)
            self.p += 1
            child = self.body(False)
            if not self._is("}"):
                raise HclError("missing '}'", self.peek().line)
            self.p += 1
            child.type, child.labels, child.line = t.text, labels, t.line
            blk.blocks.append(child)


def parse(src: str) -> Block:
    """Parse a Terraform/HCL file into a root Block. Raises HclError on malformed input."""
    return _Parser(src).body(True)
