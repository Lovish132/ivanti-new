"""Minimal OData query support matching what Ivanti's REST API accepts:
$filter (eq ne gt ge lt le, and/or/not, parentheses, contains/startswith/endswith),
$select, $orderby, $top, $skip. String comparisons are case-insensitive like
Ivanti's SQL Server backend."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

Record = dict[str, Any]
Predicate = Callable[[Record], bool]


class ODataQueryError(ValueError):
    pass


_TOKEN = re.compile(r"""
    \s*(?:
      (?P<str>'(?:[^']|'')*')
     |(?P<num>-?\d+(?:\.\d+)?)
     |(?P<lp>\() |(?P<rp>\)) |(?P<comma>,)
     |(?P<word>[A-Za-z_][A-Za-z0-9_\.]*)
    )""", re.X)

_CMP = {"eq", "ne", "gt", "ge", "lt", "le"}
_FUNCS = {"contains", "startswith", "endswith", "substringof"}


@dataclass
class Tok:
    kind: str
    value: Any


def _tokenize(s: str) -> list[Tok]:
    pos, out = 0, []
    while pos < len(s):
        if s[pos:].strip() == "":
            break
        m = _TOKEN.match(s, pos)
        if not m or m.end() == pos:
            raise ODataQueryError(f"Invalid $filter near: {s[pos:pos + 20]!r}")
        pos = m.end()
        kind = m.lastgroup
        raw = m.group(kind)
        if kind == "str":
            out.append(Tok("lit", raw[1:-1].replace("''", "'")))
        elif kind == "num":
            out.append(Tok("lit", float(raw) if "." in raw else int(raw)))
        elif kind == "word":
            low = raw.lower()
            if low in ("true", "false"):
                out.append(Tok("lit", low == "true"))
            elif low == "null":
                out.append(Tok("lit", None))
            elif low in _CMP or low in ("and", "or", "not"):
                out.append(Tok("op", low))
            else:
                out.append(Tok("id", raw))
        else:
            out.append(Tok(kind, raw))
    return out


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return v.lower()
    if isinstance(v, bool):
        return v
    return v


def _compare(op: str, a: Any, b: Any) -> bool:
    if op == "eq":
        if isinstance(a, (int, float)) and isinstance(b, str) and b.lstrip("-").isdigit():
            b = int(b)
        if isinstance(b, (int, float)) and isinstance(a, str) and a.lstrip("-").isdigit():
            a = int(a)
        return _norm(a) == _norm(b)
    if op == "ne":
        return not _compare("eq", a, b)
    if a is None or b is None:
        return False
    a, b = _norm(a), _norm(b)
    try:
        return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op]
    except TypeError:
        return str(a) > str(b) if op in ("gt", "ge") else str(a) < str(b)


class _Parser:
    def __init__(self, tokens: list[Tok], fields: set[str]):
        self.t = tokens
        self.i = 0
        self.fields = fields

    def peek(self) -> Tok | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, kind: str | None = None, value: str | None = None) -> Tok:
        tok = self.peek()
        if tok is None or (kind and tok.kind != kind) or (value and tok.value != value):
            raise ODataQueryError(f"Invalid $filter: expected {value or kind}")
        self.i += 1
        return tok

    def parse(self) -> Predicate:
        p = self.or_expr()
        if self.peek() is not None:
            raise ODataQueryError("Invalid $filter: unexpected trailing tokens")
        return p

    def or_expr(self) -> Predicate:
        left = self.and_expr()
        while (tok := self.peek()) and tok.kind == "op" and tok.value == "or":
            self.i += 1
            right = self.and_expr()
            left = (lambda l, r: lambda rec: l(rec) or r(rec))(left, right)
        return left

    def and_expr(self) -> Predicate:
        left = self.unary()
        while (tok := self.peek()) and tok.kind == "op" and tok.value == "and":
            self.i += 1
            right = self.unary()
            left = (lambda l, r: lambda rec: l(rec) and r(rec))(left, right)
        return left

    def unary(self) -> Predicate:
        tok = self.peek()
        if tok and tok.kind == "op" and tok.value == "not":
            self.i += 1
            inner = self.unary()
            return lambda rec: not inner(rec)
        if tok and tok.kind == "lp":
            self.i += 1
            inner = self.or_expr()
            self.take("rp")
            return inner
        return self.comparison()

    def operand(self) -> Callable[[Record], Any]:
        tok = self.take()
        if tok.kind == "lit":
            return lambda rec, v=tok.value: v
        if tok.kind == "id":
            name = tok.value
            if name not in self.fields:
                raise ODataQueryError(f"Field '{name}' does not exist on this business object")
            return lambda rec, n=name: rec.get(n)
        raise ODataQueryError("Invalid $filter operand")

    def comparison(self) -> Predicate:
        tok = self.peek()
        if tok and tok.kind == "id" and tok.value.lower() in _FUNCS:
            fn = tok.value.lower()
            self.i += 1
            self.take("lp")
            a = self.operand()
            self.take("comma")
            b = self.operand()
            self.take("rp")
            if fn == "substringof":  # substringof('x', Field)
                a, b = b, a

            def f(rec: Record, a=a, b=b, fn=fn) -> bool:
                hay, needle = a(rec), b(rec)
                if hay is None or needle is None:
                    return False
                hay, needle = str(hay).lower(), str(needle).lower()
                return {"contains": needle in hay, "substringof": needle in hay,
                        "startswith": hay.startswith(needle), "endswith": hay.endswith(needle)}[fn]
            return f
        left = self.operand()
        op = self.take("op")
        if op.value not in _CMP:
            raise ODataQueryError(f"Invalid $filter operator '{op.value}'")
        right = self.operand()
        return lambda rec, l=left, r=right, o=op.value: _compare(o, l(rec), r(rec))


def build_filter(expr: str | None, fields: set[str]) -> Predicate:
    if not expr or not expr.strip():
        return lambda rec: True
    return _Parser(_tokenize(expr), fields).parse()


def apply_query(rows: list[Record], fields: set[str], *, filter: str | None = None, select: str | None = None,
                orderby: str | None = None, top: int | None = None, skip: int | None = None) -> tuple[list[Record], int]:
    pred = build_filter(filter, fields)
    out = [r for r in rows if pred(r)]
    total = len(out)
    if orderby:
        for part in reversed([p.strip() for p in orderby.split(",") if p.strip()]):
            bits = part.split()
            name, desc = bits[0], len(bits) > 1 and bits[1].lower() == "desc"
            if name not in fields:
                raise ODataQueryError(f"$orderby field '{name}' does not exist on this business object")
            out.sort(key=lambda r: (r.get(name) is None, _norm(r.get(name)) if r.get(name) is not None else ""),
                     reverse=desc)
    if skip:
        out = out[skip:]
    if top is not None:
        out = out[:top]
    if select:
        cols = [c.strip() for c in select.split(",") if c.strip()]
        bad = [c for c in cols if c not in fields]
        if bad:
            raise ODataQueryError(f"$select field '{bad[0]}' does not exist on this business object")
        out = [{c: r.get(c) for c in cols} for r in out]
    return out, total


def quote(value: Any) -> str:
    """Render a Python value as an OData literal."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"
