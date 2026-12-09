"""Pure-Python evaluator for the subset of the Azure Logic Apps / Power Automate
Workflow Definition Language (WDL) used by the generated flow definitions.

Purpose: tests run the REAL generated expressions on fixture data instead of
re-implementing the rules a second time.

Entry points
    evaluate(expr, ctx)  - bare expression (no leading '@')
    render(value, ctx)   - a definition value (string / dict / list / scalar)

ctx shape (all keys optional unless an accessor needs them)
    outputs   {action: value}            outputs('X')
    body      {action: value}            body('X')
    variables {name: value}              variables('X')
    item      value                      item()
    items     {loopName: value}          items('Loop')
    trigger   dict                       triggerOutputs()   (triggerBody() -> trigger['body'])
    actions   {action: {'status': ..}}   actions('X')
    results   {scope: [..]}              result('X')
    workflow  dict                       workflow()
    parameters{name: value}              parameters('X')   ('$authentication' defaults to {})
    now       'ISO-UTC'                  utcNow()  (falls back to the real clock if absent)
    eager     bool                       if True, if() evaluates BOTH branches (strict mode, to
                                         prove no branch can throw). and/or/coalesce are always eager.

Behaviour that is not certain is marked PLATFORM-UNVERIFIED in comments; the documented
behaviour is implemented. Failures raise ExprError (the platform fails the action).
"""
import json
import math
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN

__all__ = ["ExprError", "evaluate", "render", "to_string"]


class ExprError(Exception):
    """Raised where the platform would fail the action (bad syntax, wrong type, out of range...)."""


# ----------------------------------------------------------------------------- helpers
def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _type_name(v):
    if v is None:
        return "Null"
    if isinstance(v, bool):
        return "Boolean"
    if isinstance(v, int):
        return "Integer"
    if isinstance(v, float):
        return "Float"
    if isinstance(v, str):
        return "String"
    if isinstance(v, list):
        return "Array"
    if isinstance(v, dict):
        return "Object"
    return type(v).__name__


def _fmt_float(f):
    if math.isnan(f) or math.isinf(f):
        raise ExprError("non-finite number")
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return repr(f)


def to_string(v):
    """string() semantics. null -> ''. bool -> 'True'/'False' (Logic Apps string(true) is 'True',
    .NET style; PLATFORM-UNVERIFIED on the exact casing). Objects/arrays -> compact JSON (no spaces;
    the platform's own JSON spacing is PLATFORM-UNVERIFIED, tests should not depend on it)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, str):
        return v
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return _fmt_float(v)
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def wdl_equals(a, b):
    """equals(): strictly typed. Strings compare CASE-SENSITIVELY (the common Power Automate gotcha:
    'equals' needs toLower on both sides; PLATFORM-UNVERIFIED). Numbers compare by value; bool never
    equals a number; objects/arrays compare deeply."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if is_num(a) and is_num(b):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(wdl_equals(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(wdl_equals(a[k], b[k]) for k in a)
    return False


def _u16(s):
    """Text as the cloud counts it: UTF-16 code units, so an emoji is 2 (live probe 2026-12-09, registers/cloud_behaviors.json L3, TK7)."""
    if all(ord(ch) < 0x10000 for ch in s):
        return s
    out = []
    for ch in s:
        o = ord(ch)
        if o < 0x10000:
            out.append(ch)
        else:
            o -= 0x10000
            out.append(chr(0xD800 + (o >> 10))); out.append(chr(0xDC00 + (o & 0x3FF)))
    return "".join(out)


def _from16(s):
    """Back from UTF-16 units: whole pairs become one character again; a half pair left by a cut stays as it is."""
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def _need(fn, v, kind, pos=1):
    ok = {
        "string": isinstance(v, str),
        "number": is_num(v),
        "int": is_num(v) and (isinstance(v, int) or float(v).is_integer()),
        "bool": isinstance(v, bool),
        "array": isinstance(v, list),
        "object": isinstance(v, dict),
    }[kind]
    if not ok:
        raise ExprError(f"The template language function '{fn}' expects parameter {pos} to be of type {kind}; "
                        f"the provided value is of type '{_type_name(v)}'.")
    return int(v) if kind == "int" else v


def _arity(fn, args, lo, hi=None):
    hi = lo if hi is None else hi
    if not (lo <= len(args) <= hi):
        want = str(lo) if lo == hi else f"{lo}-{hi}" if hi < 99 else f"at least {lo}"
        raise ExprError(f"The template language function '{fn}' expects {want} argument(s); got {len(args)}.")


# ----------------------------------------------------------------------------- date/time
_DT_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,7}))?)?)?\s*(Z|[+-]\d{2}:?\d{2})?\s*$")
_EPOCH0 = datetime(1, 1, 1)
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"]


def _parse_ticks(fn, s):
    """Timestamp string -> UTC ticks (100ns since 0001-01-01). A timestamp with no offset is treated as
    UTC. A numeric offset is converted to UTC (PLATFORM-UNVERIFIED)."""
    if not isinstance(s, str):
        raise ExprError(f"The template language function '{fn}' expects a timestamp string; "
                        f"the provided value is of type '{_type_name(s)}'.")
    m = _DT_RE.match(s)
    if not m:
        raise ExprError(f"The template language function '{fn}' could not parse timestamp '{s}'.")
    y, mo, d, hh, mi, ss, frac, tz = m.groups()
    try:
        dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0), int(ss or 0))
    except ValueError as e:
        raise ExprError(f"The template language function '{fn}' could not parse timestamp '{s}': {e}")
    secs = (dt - _EPOCH0).days * 86400 + (dt - _EPOCH0).seconds
    ticks = secs * 10_000_000 + int((frac or "").ljust(7, "0")[:7] or 0)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        ticks -= sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60) * 10_000_000
    return ticks


def _ticks_to_dt(fn, ticks):
    try:
        return _EPOCH0 + timedelta(seconds=ticks // 10_000_000), ticks % 10_000_000
    except OverflowError:
        raise ExprError(f"The template language function '{fn}' produced a timestamp out of range.")


def _format_dt(fn, ticks, fmt):
    dt, frac = _ticks_to_dt(fn, ticks)
    if fmt is None:
        fmt = "o"
    if not isinstance(fmt, str):
        raise ExprError(f"The template language function '{fn}' expects a format string.")
    std = {"o": "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'", "O": "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",
           "s": "yyyy-MM-dd'T'HH:mm:ss", "u": "yyyy-MM-dd HH:mm:ss'Z'",
           "d": "M/d/yyyy", "D": "dddd, MMMM dd, yyyy"}
    if len(fmt) == 1:
        if fmt not in std:
            raise ExprError(f"The template language function '{fn}': unsupported standard format '{fmt}'.")  # PLATFORM-UNVERIFIED
        fmt = std[fmt]
    out, i, n = [], 0, len(fmt)
    while i < n:
        c = fmt[i]
        if c in "'\"":
            j = fmt.find(c, i + 1)
            if j < 0:
                raise ExprError(f"The template language function '{fn}': unterminated quote in format '{fmt}'.")
            out.append(fmt[i + 1:j])
            i = j + 1
            continue
        if c == "\\" and i + 1 < n:
            out.append(fmt[i + 1])
            i += 2
            continue
        j = i
        while j < n and fmt[j] == c:
            j += 1
        k = j - i
        i = j
        if c == "y":
            out.append(f"{dt.year:04d}" if k >= 3 else f"{dt.year % 100:02d}" if k == 2 else str(dt.year % 100))
        elif c == "M":
            out.append(_MONTHS[dt.month - 1] if k >= 4 else _MONTHS[dt.month - 1][:3] if k == 3
                       else f"{dt.month:02d}" if k == 2 else str(dt.month))
        elif c == "d":
            out.append(_DAYS[dt.weekday()] if k >= 4 else _DAYS[dt.weekday()][:3] if k == 3
                       else f"{dt.day:02d}" if k == 2 else str(dt.day))
        elif c == "H":
            out.append(f"{dt.hour:02d}" if k >= 2 else str(dt.hour))
        elif c == "h":
            h12 = dt.hour % 12 or 12
            out.append(f"{h12:02d}" if k >= 2 else str(h12))
        elif c == "m":
            out.append(f"{dt.minute:02d}" if k >= 2 else str(dt.minute))
        elif c == "s":
            out.append(f"{dt.second:02d}" if k >= 2 else str(dt.second))
        elif c == "f":
            out.append(f"{frac:07d}"[:min(k, 7)])
        elif c == "F":
            out.append(f"{frac:07d}"[:min(k, 7)].rstrip("0"))
        elif c == "t":
            out.append(("AM" if dt.hour < 12 else "PM")[:k])
        elif c in "zK":
            out.append("Z" if c == "K" else "+00")  # UTC only
        else:
            out.append(c * k)
    return "".join(out)


# ----------------------------------------------------------------------------- number formatting
def _format_number(fn, num, fmt):
    num = _need(fn, num, "number", 1)
    _need(fn, fmt, "string", 2)
    d = Decimal(repr(num)) if isinstance(num, float) else Decimal(num)
    m = re.fullmatch(r"([NnFfDdPpCc])(\d*)", fmt)
    if m:  # standard formats (subset; PLATFORM-UNVERIFIED for en-US culture assumptions)
        kind, prec = m.group(1).upper(), m.group(2)
        if kind == "D":
            digits = str(abs(int(d)))
            return ("-" if d < 0 else "") + digits.rjust(int(prec or 0), "0")
        p = int(prec) if prec else 2
        if kind == "P":
            d = d * 100
        q = d.quantize(Decimal(1).scaleb(-p), rounding=ROUND_HALF_UP) if d >= 0 else \
            -(-d).quantize(Decimal(1).scaleb(-p), rounding=ROUND_HALF_UP)
        s = f"{abs(q):,.{p}f}" if kind in "NPC" else f"{abs(q):.{p}f}"
        s = ("$" if kind == "C" else "") + s + ("%" if kind == "P" else "")
        return ("-" if q < 0 else "") + s
    # custom: placeholders 0 # , .  with literal prefix/suffix
    idx = [i for i, c in enumerate(fmt) if c in "0#.,"]
    if not idx:
        return fmt
    first, last = idx[0], idx[-1]
    prefix, core, suffix = fmt[:first], fmt[first:last + 1], fmt[last + 1:]
    ipat, _, fpat = core.partition(".")
    grouping = "," in ipat
    ipat = ipat.replace(",", "")
    fpat = fpat.replace(",", "")
    min_int = ipat.count("0")
    min_frac, max_frac = fpat.count("0"), len(fpat)
    q = abs(d).quantize(Decimal(1).scaleb(-max_frac), rounding=ROUND_HALF_UP)
    s = f"{q:.{max_frac}f}"
    ip, _, fp = s.partition(".")
    ip = ip.lstrip("0").rjust(min_int, "0")
    fp = fp.rstrip("0").ljust(min_frac, "0") if max_frac else ""
    if grouping:
        ip = re.sub(r"(?<=\d)(?=(\d{3})+$)", ",", ip)
    body = ip + ("." + fp if fp else "")
    neg = d < 0 and q != 0
    return ("-" if neg else "") + prefix + body + suffix


# ----------------------------------------------------------------------------- tokenizer / parser
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
_IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


def _tokenize(src):
    toks, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
        elif c == "'":
            j, buf = i + 1, []
            while True:
                if j >= n:
                    raise ExprError(f"Unterminated string literal in expression: {src!r}")
                if src[j] == "'":
                    if j + 1 < n and src[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(src[j])
                j += 1
            toks.append(("str", "".join(buf)))
            i = j + 1
        elif c in "(),[].?":
            toks.append((c, c))
            i += 1
        elif c.isdigit() or (c == "-" and i + 1 < n and src[i + 1].isdigit()):
            m = _NUM_RE.match(src, i)
            txt = m.group(0)
            toks.append(("num", float(txt) if "." in txt else int(txt)))
            i = m.end()
        elif _IDENT_RE.match(src, i):
            m = _IDENT_RE.match(src, i)
            toks.append(("id", m.group(0)))
            i = m.end()
        else:
            raise ExprError(f"Unexpected character {c!r} at position {i} in expression: {src!r}")
    return toks


class _Parser:
    def __init__(self, src):
        self.src, self.toks, self.p = src, _tokenize(src), 0

    def peek(self):
        return self.toks[self.p][0] if self.p < len(self.toks) else None

    def next(self):
        if self.p >= len(self.toks):
            raise ExprError(f"Unexpected end of expression: {self.src!r}")
        t = self.toks[self.p]
        self.p += 1
        return t

    def expect(self, kind):
        t = self.next()
        if t[0] != kind:
            raise ExprError(f"Expected {kind!r} but found {t[1]!r} in expression: {self.src!r}")
        return t

    def parse(self):
        node = self.expr()
        if self.p != len(self.toks):
            raise ExprError(f"Unexpected token {self.toks[self.p][1]!r} in expression: {self.src!r}")
        return node

    def expr(self):
        kind, val = self.next()
        if kind in ("str", "num"):
            node = ("lit", val)
        elif kind == "id":
            if self.peek() == "(":
                self.next()
                args = []
                if self.peek() != ")":
                    while True:
                        args.append(self.expr())
                        if self.peek() == ",":
                            self.next()
                            continue
                        break
                self.expect(")")
                node = ("call", val, args)
            elif val in ("true", "false", "null"):
                node = ("lit", {"true": True, "false": False, "null": None}[val])
            else:
                raise ExprError(f"Unknown identifier {val!r} in expression: {self.src!r}")
        else:
            raise ExprError(f"Unexpected token {val!r} in expression: {self.src!r}")
        while True:
            pk = self.peek()
            if pk == "[":
                self.next()
                key = self.expr()
                self.expect("]")
                node = ("idx", node, key, False)
            elif pk == ".":
                self.next()
                node = ("idx", node, ("lit", self.expect("id")[1]), False)
            elif pk == "?":
                self.next()
                if self.peek() == "[":
                    self.next()
                    key = self.expr()
                    self.expect("]")
                    node = ("idx", node, key, True)
                elif self.peek() == ".":
                    self.next()
                    node = ("idx", node, ("lit", self.expect("id")[1]), True)
                else:
                    raise ExprError(f"Expected '[' or '.' after '?' in expression: {self.src!r}")
            else:
                return node


# ----------------------------------------------------------------------------- function library
def _lookup(fn, table, name, what):
    _need(fn, name, "string")
    if not isinstance(table, dict) or name not in table:
        raise ExprError(f"The template language function '{fn}' could not find {what} '{name}'.")
    return table[name]


def _f_and(c, *a):
    if len(a) < 2:
        raise ExprError("The template language function 'and' expects at least 2 arguments.")
    for i, x in enumerate(a, 1):
        _need("and", x, "bool", i)
    return all(a)


def _f_or(c, *a):
    if len(a) < 2:
        raise ExprError("The template language function 'or' expects at least 2 arguments.")
    for i, x in enumerate(a, 1):
        _need("or", x, "bool", i)
    return any(a)


def _f_not(c, a):
    return not _need("not", a, "bool")


def _cmp(fn, a, b):
    if is_num(a) and is_num(b):
        return (a > b) - (a < b)
    if isinstance(a, str) and isinstance(b, str):
        x, y = a.casefold(), b.casefold()  # case is ignored (live probe 2026-12-09, registers/cloud_behaviors.json G1, LE1); ordering beyond that is PLATFORM-UNVERIFIED
        return (x > y) - (x < y)
    raise ExprError(f"The template language function '{fn}' cannot compare values of type "
                    f"'{_type_name(a)}' and '{_type_name(b)}'.")


def _f_contains(c, coll, val):
    if isinstance(coll, str):
        if not isinstance(val, str):
            raise ExprError("The template language function 'contains' expects a string to search for in a string.")
        return val in coll  # case-sensitive per docs
    if isinstance(coll, list):
        return any(wdl_equals(x, val) for x in coll)
    if isinstance(coll, dict):
        _need("contains", val, "string", 2)
        return any(k.lower() == val.lower() for k in coll)  # object keys ignore case (live probe 2026-12-09, registers/cloud_behaviors.json K4)
    if coll is None:  # fails in the cloud (live probe 2026-12-09, registers/cloud_behaviors.json K5)
        raise ExprError("The template language function 'contains' expects its first argument to be an object, array or string; got 'Null'.")
    raise ExprError(f"The template language function 'contains' expects a string, array or object; got '{_type_name(coll)}'.")


def _f_startswith(c, s, p):
    _need("startsWith", s, "string", 1); _need("startsWith", p, "string", 2)
    return s.lower().startswith(p.lower())  # docs: not case-sensitive


def _f_endswith(c, s, p):
    _need("endsWith", s, "string", 1); _need("endsWith", p, "string", 2)
    return s.lower().endswith(p.lower())  # docs: not case-sensitive


def _f_empty(c, v):
    if v is None:
        return True
    if isinstance(v, (str, list, dict)):
        return len(v) == 0
    raise ExprError(f"The template language function 'empty' expects a string, array or object; got '{_type_name(v)}'.")


def _f_coalesce(c, *a):
    _arity("coalesce", a, 1, 99)
    for x in a:
        if x is not None:
            return x
    return None


def _f_concat(c, *a):
    _arity("concat", a, 1, 99)
    if all(isinstance(x, list) for x in a):
        return [e for x in a for e in x]
    return "".join(to_string(x) for x in a)  # PLATFORM-UNVERIFIED for non-string args


def _f_substring(c, s, start, length=None):
    s = _u16(_need("substring", s, "string", 1))
    start = _need("substring", start, "int", 2)
    # Platform rule (live probe 2026-12-09): start must be < length of the text, so substring('',0,0),
    # substring('abc',3,0) and substring('abc',3) all FAIL the action. take(x,n) is the safe way to cut text.
    if start < 0 or start >= len(s):
        raise ExprError(f"The template language function 'substring' parameter 'startIndex' is out of range "
                        f"(start={start}, length of text={len(s)}; start must be less than the length).")
    if length is None:
        length = len(s) - start
    else:
        length = _need("substring", length, "int", 3)
    if length < 0 or start + length > len(s):
        raise ExprError(f"The template language function 'substring' is out of range "
                        f"(start={start}, length={length}, length of text={len(s)}).")
    return _from16(s[start:start + length])


def _numbers(fn, a):
    for i, x in enumerate(a, 1):
        _need(fn, x, "number", i)


def _f_minmax(fn, pick):
    def f(c, *a):
        vals = a[0] if len(a) == 1 and isinstance(a[0], list) else a
        if not vals:
            raise ExprError(f"The template language function '{fn}' needs at least one value.")
        _numbers(fn, vals)
        return pick(vals)
    return f


def _f_add(c, a, b):
    _numbers("add", (a, b)); return a + b


def _f_sub(c, a, b):
    _numbers("sub", (a, b)); return a - b


def _f_mul(c, a, b):
    _numbers("mul", (a, b)); return a * b


def _f_div(c, a, b):
    _numbers("div", (a, b))
    if b == 0:
        raise ExprError("The template language function 'div' cannot divide by zero.")
    if isinstance(a, int) and isinstance(b, int):
        q = abs(a) // abs(b)  # integer division truncating toward zero (documented: div(11,5) = 2)
        return q if (a >= 0) == (b >= 0) else -q
    return a / b


def _f_mod(c, a, b):
    _numbers("mod", (a, b))
    if b == 0:
        raise ExprError("The template language function 'mod' cannot divide by zero.")
    r = math.fmod(a, b)  # sign follows the dividend (.NET); PLATFORM-UNVERIFIED
    return int(r) if isinstance(a, int) and isinstance(b, int) else r


def _f_int(c, v):
    if isinstance(v, str):
        v = v.strip()  # surrounding spaces are allowed (live probe 2026-12-09, registers/cloud_behaviors.json IN3)
        if not re.fullmatch(r"[+-]?\d+", v):
            raise ExprError(f"The template language function 'int' was invoked with a parameter that is not valid. "
                            f"The value cannot be converted to the target type: {v!r}.")
        return int(v)
    if is_num(v):
        return int(v)  # truncates toward zero; PLATFORM-UNVERIFIED for floats
    raise ExprError(f"The template language function 'int' cannot convert a value of type '{_type_name(v)}'.")


def _f_string(c, v):
    return to_string(v)


def _f_length(c, v):
    if isinstance(v, str):
        return len(_u16(v))
    if isinstance(v, list):  # an object fails in the cloud (live probe 2026-12-09, registers/cloud_behaviors.json L5)
        return len(v)
    raise ExprError(f"The template language function 'length' expects an array or a string; got '{_type_name(v)}'.")


def _f_lower(c, s):
    return _need("toLower", s, "string").lower()


def _f_upper(c, s):
    return _need("toUpper", s, "string").upper()


def _f_indexof(c, s, find):
    # WDL docs: indexOf is NOT case-sensitive; -1 when absent.
    s = _need("indexOf", s, "string", 1); find = _need("indexOf", find, "string", 2)
    return _u16(s.lower()).find(_u16(find.lower()))


def _f_lastindexof(c, s, find):
    # Same case rule as indexOf (not case-sensitive); -1 when absent.
    s = _need("lastIndexOf", s, "string", 1); find = _need("lastIndexOf", find, "string", 2)
    return _u16(s.lower()).rfind(_u16(find.lower()))


def _f_skip(c, coll, n):
    n = _need("skip", n, "int", 2)
    if n < 0:
        raise ExprError("The template language function 'skip' count must not be negative.")
    if isinstance(coll, str):
        return _from16(_u16(coll)[n:])
    if isinstance(coll, list):
        return coll[n:]
    raise ExprError(f"The template language function 'skip' expects an array or string; got '{_type_name(coll)}'.")


def _f_trim(c, s):
    return _need("trim", s, "string").strip()


def _f_replace(c, s, old, new):
    _need("replace", s, "string", 1); _need("replace", old, "string", 2); _need("replace", new, "string", 3)
    if old == "":
        raise ExprError("The template language function 'replace' parameter 'oldValue' must not be empty.")
    return s.replace(old, new)  # case-sensitive per docs


def _f_split(c, s, delim):
    _need("split", s, "string", 1); _need("split", delim, "string", 2)
    if delim == "":
        return [s]  # an empty delimiter does not split (live probe 2026-12-09, registers/cloud_behaviors.json SP4)
    # The delimiter is the WHOLE separator string, not a set of characters (live probe 2026-12-09, registers/cloud_behaviors.json SP3).
    return s.split(delim)


def _f_first(c, v):
    if isinstance(v, str):
        return _from16(_u16(v)[:1])
    if isinstance(v, list):
        return v[0] if v else None  # empty array -> null
    raise ExprError(f"The template language function 'first' expects an array or string; got '{_type_name(v)}'.")  # null: PLATFORM-UNVERIFIED


def _f_last(c, v):
    if isinstance(v, str):
        return _from16(_u16(v)[-1:])
    if isinstance(v, list):
        return v[-1] if v else None
    raise ExprError(f"The template language function 'last' expects an array or string; got '{_type_name(v)}'.")


def _f_join(c, arr, delim):
    _need("join", arr, "array", 1); _need("join", delim, "string", 2)
    return delim.join(to_string(x) for x in arr)  # PLATFORM-UNVERIFIED for non-string elements


def _f_intersection(c, *a):
    """Items present in every array (first array's order, de-duplicated)."""
    _arity("intersection", a, 2, 99)
    if not all(isinstance(x, list) for x in a):
        raise ExprError("The template language function 'intersection' expects arrays in this evaluator.")
    out = []
    for e in a[0]:
        if all(any(wdl_equals(e, o) for o in x) for x in a[1:]) and not any(wdl_equals(e, o) for o in out):
            out.append(e)
    return out


def _f_union(c, *a):
    _arity("union", a, 2, 99)
    if all(isinstance(x, list) for x in a):
        out = []
        for x in a:
            for e in x:
                if not any(wdl_equals(e, o) for o in out):  # dedupe also within one array: PLATFORM-UNVERIFIED
                    out.append(e)
        return out
    if all(isinstance(x, dict) for x in a):
        out = {}
        for x in a:
            out.update(x)  # last wins
        return out
    raise ExprError("The template language function 'union' expects all arrays or all objects.")


def _f_range(c, start, count):
    start = _need("range", start, "int", 1)
    count = _need("range", count, "int", 2)
    if count < 0:
        raise ExprError("The template language function 'range' count must not be negative.")
    return list(range(start, start + count))


def _f_take(c, coll, n):
    n = _need("take", n, "int", 2)
    if n < 0:
        raise ExprError("The template language function 'take' count must not be negative.")
    if isinstance(coll, str):
        return _from16(_u16(coll)[:n])
    if isinstance(coll, list):
        return coll[:n]
    raise ExprError(f"The template language function 'take' expects an array or string; got '{_type_name(coll)}'.")


def _f_createarray(c, *a):
    # createArray() with NO arguments fails in the cloud (live probe 2026-12-09, registers/cloud_behaviors.json CA1, CO4, EM3, F2, J2, LA2). Use json('[]').
    if not a:
        raise ExprError("The template language function 'createArray' expects a comma separated list of parameters; it was invoked with none.")
    return list(a)


def _f_json(c, v):
    if isinstance(v, (dict, list)):
        return v  # PLATFORM-UNVERIFIED
    _need("json", v, "string")
    try:
        return json.loads(v)
    except ValueError as e:
        raise ExprError(f"The template language function 'json' parameter is not valid JSON: {e}")


def _f_formatnumber(c, n, fmt, locale=None):
    return _format_number("formatNumber", n, fmt)


def _f_formatdatetime(c, ts, fmt=None):
    return _format_dt("formatDateTime", _parse_ticks("formatDateTime", ts), fmt)


def _f_ticks(c, ts):
    return _parse_ticks("ticks", ts)


def _no_offset(ts):
    m = _DT_RE.match(ts) if isinstance(ts, str) else None
    return bool(m) and not m.group(8)


def _adder(fn, unit_ticks):
    def f(c, ts, n, fmt=None):
        n = _need(fn, n, "number", 2)
        if fmt is None and _no_offset(ts):  # a timestamp with no offset comes back with no 'Z' (live probe 2026-12-09, registers/cloud_behaviors.json AD2)
            fmt = "yyyy-MM-dd'T'HH:mm:ss.fffffff"
        return _format_dt(fn, _parse_ticks(fn, ts) + int(round(n * unit_ticks)), fmt)
    return f


def _f_utcnow(c, fmt=None):
    now = c.get("now")
    if now is None:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # not deterministic; inject ctx['now']
    return _format_dt("utcNow", _parse_ticks("utcNow", now), fmt)


def _f_decode(c, s):
    return urllib.parse.unquote_plus(_need("decodeUriComponent", s, "string"))  # '+' becomes a space (live probe 2026-12-09, registers/cloud_behaviors.json D3)


def _sort_key(fn, v):
    if is_num(v):
        return (0, v)
    if isinstance(v, str):
        return (1, v)
    raise ExprError(f"The template language function '{fn}' can only sort numbers or strings; got '{_type_name(v)}'.")


def _f_sort(c, arr, key=None):
    _need("sort", arr, "array", 1)
    if key is not None:
        _need("sort", key, "string", 2)
        vals = []
        for e in arr:
            if not isinstance(e, dict) or key not in e:
                raise ExprError(f"The template language function 'sort' element has no property '{key}'.")
            vals.append(e[key])
    else:
        vals = arr
    kinds = {_sort_key("sort", v)[0] for v in vals}
    if len(kinds) > 1:
        raise ExprError("The template language function 'sort' cannot sort mixed value types.")
    order = sorted(range(len(arr)), key=lambda i: _sort_key("sort", vals[i])[1])  # stable, ordinal
    return [arr[i] for i in order]


# accessors
def _f_outputs(c, name):
    return _lookup("outputs", c.get("outputs"), name, "action")


def _f_body(c, name):
    return _lookup("body", c.get("body"), name, "action")


def _f_variables(c, name):
    return _lookup("variables", c.get("variables"), name, "variable")


def _f_item(c):
    if "item" not in c:
        raise ExprError("The template language function 'item' was used outside a loop/filter (ctx has no 'item').")
    return c["item"]


def _f_items(c, name):
    return _lookup("items", c.get("items"), name, "loop")


def _f_triggeroutputs(c):
    if "trigger" not in c:
        raise ExprError("The template language function 'triggerOutputs' has no trigger in ctx.")
    return c["trigger"]


def _f_triggerbody(c):
    t = _f_triggeroutputs(c)
    return t.get("body") if isinstance(t, dict) else None


def _f_actions(c, name):
    return _lookup("actions", c.get("actions"), name, "action")


def _f_result(c, name):
    return _lookup("result", c.get("results"), name, "scope")


def _f_workflow(c):
    return c.get("workflow", {"name": "test-flow", "run": {"name": "test-run"}, "id": "/workflows/test-flow"})


def _f_parameters(c, name):
    params = c.get("parameters") or {}
    if name == "$authentication" and name not in params:
        return {}
    return _lookup("parameters", params, name, "parameter")


def _compare_fn(fn, test):
    def f(c, a, b):
        return test(_cmp(fn, a, b))
    return f


FUNCTIONS = {
    "and": _f_and, "or": _f_or, "not": _f_not,
    "equals": lambda c, a, b: wdl_equals(a, b),
    "greater": _compare_fn("greater", lambda r: r > 0),
    "greaterorequals": _compare_fn("greaterOrEquals", lambda r: r >= 0),
    "less": _compare_fn("less", lambda r: r < 0),
    "lessorequals": _compare_fn("lessOrEquals", lambda r: r <= 0),
    "contains": _f_contains, "startswith": _f_startswith, "endswith": _f_endswith,
    "empty": _f_empty, "coalesce": _f_coalesce, "concat": _f_concat, "substring": _f_substring,
    "min": _f_minmax("min", min), "max": _f_minmax("max", max),
    "add": _f_add, "sub": _f_sub, "mul": _f_mul, "div": _f_div, "mod": _f_mod,
    "int": _f_int, "string": _f_string, "length": _f_length,
    "tolower": _f_lower, "toupper": _f_upper, "trim": _f_trim, "indexof": _f_indexof, "replace": _f_replace, "split": _f_split,
    "first": _f_first, "last": _f_last, "join": _f_join, "union": _f_union, "take": _f_take, "range": _f_range, "intersection": _f_intersection, "skip": _f_skip, "lastindexof": _f_lastindexof,
    "createarray": _f_createarray, "json": _f_json, "sort": _f_sort,
    "formatnumber": _f_formatnumber, "formatdatetime": _f_formatdatetime, "ticks": _f_ticks,
    "adddays": _adder("addDays", 864_000_000_000), "addhours": _adder("addHours", 36_000_000_000),
    "addminutes": _adder("addMinutes", 600_000_000), "addseconds": _adder("addSeconds", 10_000_000),
    "utcnow": _f_utcnow, "decodeuricomponent": _f_decode,
    "outputs": _f_outputs, "body": _f_body, "variables": _f_variables, "item": _f_item, "items": _f_items,
    "triggeroutputs": _f_triggeroutputs, "triggerbody": _f_triggerbody, "actions": _f_actions,
    "result": _f_result, "workflow": _f_workflow, "parameters": _f_parameters,
}


# ----------------------------------------------------------------------------- evaluation
def _index(base, key, nullsafe):
    if base is None:
        if nullsafe:
            return None
        raise ExprError(f"Cannot read property {key!r} of null (use ?[...] for null-safe access).")
    if isinstance(base, dict):
        if not isinstance(key, str):
            raise ExprError(f"Object property name must be a string; got '{_type_name(key)}'.")
        if key in base:
            return base[key]
        for k in base:  # property names ignore case (live probe 2026-12-09, registers/cloud_behaviors.json JS3)
            if k.lower() == key.lower():
                return base[k]
        if nullsafe:
            return None
        raise ExprError(f"Property {key!r} does not exist on the object (use ?[...] for null-safe access).")
    if isinstance(base, list):
        if not (is_num(key) and float(key).is_integer()):
            raise ExprError(f"Array index must be an integer; got '{_type_name(key)}'.")
        k = int(key)
        if 0 <= k < len(base):
            return base[k]
        if nullsafe:
            return None
        raise ExprError(f"Array index {k} is out of range (length {len(base)}).")
    raise ExprError(f"Cannot index into a value of type '{_type_name(base)}'.")


def _eval(node, ctx):
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "idx":
        return _index(_eval(node[1], ctx), _eval(node[2], ctx), node[3])
    _, name, args = node
    lname = name.lower()
    if lname == "if":
        if len(args) != 3:
            raise ExprError(f"The template language function 'if' expects 3 arguments; got {len(args)}.")
        cond = _eval(args[0], ctx)
        _need("if", cond, "bool", 1)  # a non-boolean condition fails (PLATFORM-UNVERIFIED for 'true' strings)
        if ctx.get("eager"):
            a, b = _eval(args[1], ctx), _eval(args[2], ctx)
            return a if cond else b
        return _eval(args[1] if cond else args[2], ctx)
    if lname in ("and", "or", "coalesce") and not ctx.get("eager"):
        # The cloud stops at the first argument that decides the answer (live probe 2026-12-09, registers/cloud_behaviors.json A2, O2; coalesce: CO5).
        _arity(lname, args, 1 if lname == "coalesce" else 2, 99)
        for a in args:
            v = _eval(a, ctx)
            if lname == "coalesce":
                if v is not None:
                    return v
                continue
            _need(lname, v, "bool")
            if v is (lname == "or"):
                return v
        return None if lname == "coalesce" else (lname == "and")
    fn = FUNCTIONS.get(lname)
    if fn is None:
        raise ExprError(f"The template language function '{name}' is not supported or does not exist.")
    vals = [_eval(a, ctx) for a in args]
    try:
        return fn(ctx, *vals)
    except ExprError:
        raise
    except TypeError as e:
        raise ExprError(f"The template language function '{name}' was invoked with wrong arguments: {e}")
    except (OverflowError, ValueError, ArithmeticError) as e:
        raise ExprError(f"The template language function '{name}' failed: {e}")


def evaluate(expr, ctx=None):
    """Evaluate a bare expression (no leading '@') against ctx."""
    if not isinstance(expr, str):
        raise ExprError(f"Expression must be a string; got {_type_name(expr)}.")
    return _eval(_Parser(expr).parse(), ctx or {})


def _scan_interp_end(s, i):
    """s[i:] starts just after '@{'. Return index of the closing '}' (outside string literals)."""
    n, in_str = len(s), False
    j = i
    while j < n:
        c = s[j]
        if in_str:
            if c == "'":
                if j + 1 < n and s[j + 1] == "'":
                    j += 2
                    continue
                in_str = False
        elif c == "'":
            in_str = True
        elif c == "}":
            return j
        j += 1
    raise ExprError(f"Unterminated '@{{' interpolation in: {s!r}")


def _render_str(s, ctx):
    if s.startswith("@@"):
        return s[1:]  # '@@' escapes a literal '@'
    if s.startswith("@") and "@{" not in s:
        return evaluate(s[1:], ctx)
    if "@{" not in s and "@@" not in s:
        return s
    out, i, n = [], 0, len(s)
    while i < n:
        if s.startswith("@{", i):
            end = _scan_interp_end(s, i + 2)
            out.append(to_string(evaluate(s[i + 2:end], ctx)))
            i = end + 1
        elif s.startswith("@@", i):
            out.append("@")
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def render(value, ctx=None):
    """Render a definition value: expression strings are evaluated, dicts/lists recursed, rest as-is."""
    ctx = ctx or {}
    if isinstance(value, str):
        return _render_str(value, ctx)
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    return value
