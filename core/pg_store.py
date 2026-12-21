"""PostgreSQL document store with a pymongo-compatible API.

The SEAL services were written against pymongo (``find``, ``update_one``,
``aggregate`` ...).  Rather than rewrite ~600 call sites, this module exposes the
same collection API on top of PostgreSQL:

* each collection is a table ``(_id text primary key, doc jsonb)``;
* a SQL ``jsonb @>`` pre-filter narrows candidate rows where it is safe;
* the *full* Mongo filter is always re-evaluated in Python, so the SQL step is
  only an optimisation and can never change results;
* updates run inside a transaction with ``SELECT ... FOR UPDATE`` (atomic);
* ``PgGridFS`` replaces GridFS using a ``bytea`` table.

Connection settings come from ``core.config`` (see ``.env.example``).
"""

from __future__ import annotations

import atexit
import base64
import copy
import functools
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

import psycopg
from bson import ObjectId
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool, PoolTimeout
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger("seal.postgres")


def _setup_logging() -> None:
    """Make ``seal.*`` log lines visible under uvicorn (which leaves the root logger bare)."""
    seal_logger = logging.getLogger("seal")
    if seal_logger.handlers or logging.getLogger().handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    seal_logger.addHandler(handler)
    level = os.getenv("SEAL_LOG_LEVEL", "INFO").upper()
    seal_logger.setLevel(getattr(logging, level, logging.INFO))


_setup_logging()

_MISSING = object()


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class DatabaseError(Exception):
    """Base class for storage errors raised by the Postgres backend."""


class DatabaseConnectionError(DatabaseError, ConnectionError):
    """PostgreSQL could not be reached / authenticated."""


class UnsupportedOperationError(DatabaseError, NotImplementedError):
    """A Mongo feature that the Postgres adapter does not implement."""


class NoFile(DatabaseError):
    """File not found in the file store (mirrors ``gridfs.errors.NoFile``)."""


# ---------------------------------------------------------------------------
# JSON codec (preserves ObjectId / datetime / bytes / NaN across jsonb)
# ---------------------------------------------------------------------------
def _encode(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return {"$num": "nan"}
        if math.isinf(value):
            return {"$num": "inf" if value > 0 else "-inf"}
        return value
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, dict):
        return {str(k): _encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_encode(v) for v in value]
    if isinstance(value, ObjectId):
        return {"$oid": str(value)}
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return {"$date": value.isoformat(timespec="microseconds")}
    if isinstance(value, date):
        return {"$date": datetime(value.year, value.month, value.day).isoformat(timespec="microseconds")}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bin": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return {"$uuid": str(value)}
    if isinstance(value, re.Pattern):
        return {"$re": value.pattern, "$flags": value.flags}
    if type(value).__name__ == "Decimal128":  # bson.decimal128.Decimal128
        return float(value.to_decimal())
    if hasattr(value, "item") and callable(value.item):  # numpy scalar
        try:
            return _encode(value.item())
        except Exception:  # pragma: no cover - defensive
            pass
    if hasattr(value, "tolist") and callable(value.tolist):  # numpy array
        return _encode(value.tolist())
    raise TypeError(f"Cannot store value of type {type(value).__name__} in PostgreSQL document store")


def _decode(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode(v) for v in value]
    if isinstance(value, dict):
        if len(value) <= 2:
            if "$oid" in value and len(value) == 1:
                return ObjectId(value["$oid"])
            if "$date" in value and len(value) == 1:
                return datetime.fromisoformat(value["$date"])
            if "$bin" in value and len(value) == 1:
                return base64.b64decode(value["$bin"])
            if "$num" in value and len(value) == 1:
                return float(value["$num"])
            if "$uuid" in value and len(value) == 1:
                return uuid.UUID(value["$uuid"])
            if "$re" in value and "$flags" in value:
                return re.compile(value["$re"], value["$flags"])
        return {k: _decode(v) for k, v in value.items()}
    return value


def _dumps(value: Any) -> str:
    return json.dumps(_encode(value), ensure_ascii=False, separators=(",", ":"))


def _id_key(value: Any) -> str:
    """Type-prefixed text key used as the table primary key."""
    if isinstance(value, ObjectId):
        return f"o:{value}"
    if isinstance(value, str):
        return f"s:{value}"
    if isinstance(value, bool):
        return f"b:{value}"
    if isinstance(value, int):
        return f"i:{value}"
    if isinstance(value, float):
        return f"f:{value!r}"
    return f"j:{_dumps(value)}"


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------
def _get_path(doc: Any, path: str) -> List[Any]:
    """All values reachable at a dotted path (Mongo array-traversal semantics).

    Returns an empty list when the path does not exist.
    """
    parts = path.split(".")
    current: List[Any] = [doc]
    for part in parts:
        nxt: List[Any] = []
        for item in current:
            if isinstance(item, dict):
                if part in item:
                    nxt.append(item[part])
            elif isinstance(item, list):
                if part.isdigit():
                    idx = int(part)
                    if idx < len(item):
                        nxt.append(item[idx])
                else:
                    for el in item:
                        if isinstance(el, dict) and part in el:
                            nxt.append(el[part])
        current = nxt
        if not current:
            return []
    return current


def _set_path(doc: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cur: Any = doc
    for i, part in enumerate(parts[:-1]):
        if isinstance(cur, list):
            idx = int(part)
            while len(cur) <= idx:
                cur.append(None)
            if not isinstance(cur[idx], (dict, list)):
                cur[idx] = {}
            cur = cur[idx]
        else:
            nxt = cur.get(part)
            if not isinstance(nxt, (dict, list)):
                nxt = {}
                cur[part] = nxt
            cur = nxt
    last = parts[-1]
    if isinstance(cur, list):
        idx = int(last)
        while len(cur) <= idx:
            cur.append(None)
        cur[idx] = value
    else:
        cur[last] = value


def _unset_path(doc: Dict[str, Any], path: str) -> None:
    parts = path.split(".")
    cur: Any = doc
    for part in parts[:-1]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return
    last = parts[-1]
    if isinstance(cur, dict):
        cur.pop(last, None)
    elif isinstance(cur, list) and last.isdigit() and int(last) < len(cur):
        cur[int(last)] = None


# ---------------------------------------------------------------------------
# Value comparison (BSON-like ordering)
# ---------------------------------------------------------------------------
def _type_rank(v: Any) -> float:
    if v is None:
        return 1
    if isinstance(v, bool):
        return 7
    if isinstance(v, (int, float)):
        return 2
    if isinstance(v, str):
        return 3
    if isinstance(v, dict):
        return 4
    if isinstance(v, list):
        return 5
    if isinstance(v, (bytes, bytearray)):
        return 6
    if isinstance(v, ObjectId):
        return 6.5  # type: ignore[return-value]
    if isinstance(v, datetime):
        return 8
    return 9


def _cmp(a: Any, b: Any) -> int:
    ra, rb = _type_rank(a), _type_rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if isinstance(a, dict):
        for (ka, va), (kb, vb) in zip(a.items(), b.items()):
            if ka != kb:
                return -1 if ka < kb else 1
            c = _cmp(va, vb)
            if c:
                return c
        return (len(a) > len(b)) - (len(a) < len(b))
    if isinstance(a, list):
        for va, vb in zip(a, b):
            c = _cmp(va, vb)
            if c:
                return c
        return (len(a) > len(b)) - (len(a) < len(b))
    try:
        return (a > b) - (a < b)
    except TypeError:
        sa, sb = str(a), str(b)
        return (sa > sb) - (sa < sb)


def _comparable(a: Any, b: Any) -> bool:
    """Mongo range operators only compare values of the same BSON type."""
    if a is None or b is None:
        return a is None and b is None
    return _type_rank(a) == _type_rank(b)


def _eq(a: Any, b: Any) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_eq(a[k], b[k]) for k in a)
    return a == b


_sort_key = functools.cmp_to_key(_cmp)


# ---------------------------------------------------------------------------
# Query matching
# ---------------------------------------------------------------------------
def _regex_of(pattern: Any, options: str = "") -> re.Pattern:
    if isinstance(pattern, re.Pattern):
        return pattern
    flags = 0
    if "i" in options:
        flags |= re.IGNORECASE
    if "m" in options:
        flags |= re.MULTILINE
    if "s" in options:
        flags |= re.DOTALL
    if "x" in options:
        flags |= re.VERBOSE
    return re.compile(pattern, flags)


def _is_operator_dict(v: Any) -> bool:
    return isinstance(v, dict) and bool(v) and all(isinstance(k, str) and k.startswith("$") for k in v)


def _scalar_match(candidate: Any, expected: Any) -> bool:
    """Equality of one candidate vs expected, with array-contains semantics."""
    if isinstance(expected, re.Pattern):
        if isinstance(candidate, str):
            return expected.search(candidate) is not None
        if isinstance(candidate, list):
            return any(isinstance(c, str) and expected.search(c) for c in candidate)
        return False
    if _eq(candidate, expected):
        return True
    if isinstance(candidate, list):
        return any(_eq(c, expected) for c in candidate)
    return False


def _match_operators(values: List[Any], ops: Dict[str, Any]) -> bool:
    """Evaluate an operator dict against the values found at a path."""
    exists = bool(values)
    opts = ops.get("$options", "")
    for op, arg in ops.items():
        if op == "$options":
            continue
        if op == "$eq":
            ok = (not exists and arg is None) or any(_scalar_match(v, arg) or (v is None and arg is None) for v in values)
        elif op == "$ne":
            ok = not ((not exists and arg is None) or any(_scalar_match(v, arg) or (v is None and arg is None) for v in values))
        elif op in ("$gt", "$gte", "$lt", "$lte"):
            ok = False
            for v in values:
                cands = v if isinstance(v, list) else [v]
                for c in cands:
                    if not _comparable(c, arg):
                        continue
                    r = _cmp(c, arg)
                    if (op == "$gt" and r > 0) or (op == "$gte" and r >= 0) or (op == "$lt" and r < 0) or (op == "$lte" and r <= 0):
                        ok = True
                        break
                if ok:
                    break
        elif op == "$in":
            if not isinstance(arg, (list, tuple, set)):
                raise ValueError("$in needs an array")
            ok = any(
                (not exists and a is None)
                or any(_scalar_match(v, a) or (v is None and a is None) for v in values)
                for a in arg
            )
        elif op == "$nin":
            ok = not _match_operators(values, {"$in": arg})
        elif op == "$exists":
            ok = exists == bool(arg)
        elif op == "$regex":
            rx = _regex_of(arg, opts)
            ok = any(
                (isinstance(v, str) and rx.search(v))
                or (isinstance(v, list) and any(isinstance(c, str) and rx.search(c) for c in v))
                for v in values
            )
        elif op == "$not":
            inner = {"$regex": arg} if isinstance(arg, re.Pattern) else arg
            ok = not _match_operators(values, inner)
        elif op == "$size":
            ok = any(isinstance(v, list) and len(v) == arg for v in values)
        elif op == "$all":
            ok = any(isinstance(v, list) and all(any(_eq(x, a) for x in v) for a in arg) for v in values) or (
                any(not isinstance(v, list) and all(_eq(v, a) for a in arg) for v in values)
            )
        elif op == "$elemMatch":
            ok = False
            for v in values:
                if not isinstance(v, list):
                    continue
                for el in v:
                    if _is_operator_dict(arg):
                        if _match_operators([el], arg):
                            ok = True
                            break
                    elif isinstance(el, dict) and _match_filter(el, arg):
                        ok = True
                        break
                if ok:
                    break
        elif op == "$type":
            names = {"string": str, "double": float, "int": int, "bool": bool, "array": list, "object": dict, "null": type(None)}
            want = names.get(arg) if isinstance(arg, str) else None
            ok = want is not None and any(isinstance(v, want) for v in values)
        elif op == "$mod":
            ok = any(isinstance(v, (int, float)) and v % arg[0] == arg[1] for v in values)
        else:
            raise UnsupportedOperationError(f"Query operator {op} is not supported by the PostgreSQL backend")
        if not ok:
            return False
    return True


def _match_filter(doc: Dict[str, Any], flt: Optional[Dict[str, Any]]) -> bool:
    if not flt:
        return True
    for key, cond in flt.items():
        if key == "$and":
            if not all(_match_filter(doc, c) for c in cond):
                return False
        elif key == "$or":
            if not any(_match_filter(doc, c) for c in cond):
                return False
        elif key == "$nor":
            if any(_match_filter(doc, c) for c in cond):
                return False
        elif key.startswith("$"):
            raise UnsupportedOperationError(f"Top-level operator {key} is not supported by the PostgreSQL backend")
        else:
            values = _get_path(doc, key)
            if _is_operator_dict(cond):
                if not _match_operators(values, cond):
                    return False
            else:
                if not values:
                    if cond is not None:
                        return False
                elif not any(_scalar_match(v, cond) or (v is None and cond is None) for v in values):
                    return False
    return True


# ---- SQL push-down -----------------------------------------------------
def _pushable(v: Any) -> bool:
    return isinstance(v, (str, bool)) or (isinstance(v, int) and not isinstance(v, bool))


def _pushdown(flt: Optional[Dict[str, Any]]) -> Tuple[Optional[str], List[Tuple[str, str]]]:
    """Return ``(id_key, [(eq_json, contains_json), ...])`` over-approximating ``flt``.

    Only plain top-level equality on str/bool/int is pushed down.  Each key
    becomes ``doc @> {k: v} OR doc @> {k: [v]}`` (scalar equality or array
    membership, matching Mongo semantics).  Everything else is left to the
    Python matcher, which always re-checks every candidate row.
    """
    if not flt:
        return None, []
    id_key: Optional[str] = None
    pairs: List[Tuple[str, str]] = []
    for key, cond in flt.items():
        if key.startswith("$") or "." in key:
            continue
        if key == "_id":
            if isinstance(cond, (str, ObjectId)):
                id_key = _id_key(cond)
            continue
        if _pushable(cond):
            pairs.append((json.dumps({key: cond}, ensure_ascii=False), json.dumps({key: [cond]}, ensure_ascii=False)))
    return id_key, pairs


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------
def _projection_tree(paths) -> Dict[str, Any]:
    """Turn dotted inclusion paths into a nested dict; ``True`` marks a kept field."""
    tree: Dict[str, Any] = {}
    for path in paths:
        parts = path.split(".")
        node = tree
        for part in parts[:-1]:
            child = node.get(part)
            if child is True:  # a parent path already keeps the whole field
                break
            node = node.setdefault(part, {})
        else:
            node[parts[-1]] = True
    return tree


def _include_fields(value: Any, tree: Dict[str, Any]) -> Any:
    """Mongo inclusion projection of ``value``.

    Arrays are walked at any depth and the projection is applied to every
    element (sub-documents and nested arrays are kept, scalars are dropped),
    so ``result.score`` on ``result: [[{score, ...}], ...]`` keeps the
    list-of-lists shape. Array elements without the field stay as ``{}`` so
    positions line up. Outside arrays, a sub-document with none of the
    requested fields is left out, as this store has always done.
    """
    if isinstance(value, list):
        return [_include_fields(el, tree) for el in value if isinstance(el, (dict, list))]
    out: Dict[str, Any] = {}
    for key, item in value.items():
        sub = tree.get(key)
        if sub is True:
            out[key] = copy.deepcopy(item)
        elif sub is not None and isinstance(item, (dict, list)):
            projected = _include_fields(item, sub)
            if isinstance(item, list) or projected:
                out[key] = projected
    return out


def _project(doc: Dict[str, Any], projection: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not projection:
        return doc
    include = {k for k, v in projection.items() if v and k != "_id"}
    exclude = {k for k, v in projection.items() if not v and k != "_id"}
    show_id = projection.get("_id", 1)
    if include:
        out: Dict[str, Any] = {}
        if show_id and "_id" in doc:
            out["_id"] = doc["_id"]
        out.update(_include_fields({k: v for k, v in doc.items() if k != "_id"}, _projection_tree(include)))
        return out
    out = copy.deepcopy(doc)
    for path in exclude:
        _unset_path(out, path)
    if not show_id:
        out.pop("_id", None)
    return out


# ---------------------------------------------------------------------------
# Update operators
# ---------------------------------------------------------------------------
def _numeric_add(a: Any, b: Any) -> Any:
    return (a or 0) + b


def _apply_update(doc: Dict[str, Any], update: Dict[str, Any], inserting: bool = False) -> bool:
    """Apply a Mongo update document in place; return True if the doc changed."""
    before = copy.deepcopy(doc)
    if not update or not all(k.startswith("$") for k in update):
        raise ValueError("update only works with $ operators (use replace_one for replacement)")
    for op, spec in update.items():
        for path, arg in spec.items():
            if path == "_id" and op != "$setOnInsert":
                if op == "$set" and arg == doc.get("_id"):
                    continue
                raise ValueError("Performing an update on the path '_id' would modify the immutable field '_id'")
            cur = _get_path(doc, path)
            curv = cur[0] if cur else _MISSING
            if op == "$set":
                _set_path(doc, path, copy.deepcopy(arg))
            elif op == "$setOnInsert":
                if inserting:
                    _set_path(doc, path, copy.deepcopy(arg))
            elif op == "$unset":
                _unset_path(doc, path)
            elif op == "$inc":
                _set_path(doc, path, _numeric_add(None if curv is _MISSING else curv, arg))
            elif op == "$mul":
                _set_path(doc, path, (0 if curv is _MISSING else curv) * arg)
            elif op == "$min":
                if curv is _MISSING or _cmp(arg, curv) < 0:
                    _set_path(doc, path, copy.deepcopy(arg))
            elif op == "$max":
                if curv is _MISSING or _cmp(arg, curv) > 0:
                    _set_path(doc, path, copy.deepcopy(arg))
            elif op == "$rename":
                if curv is not _MISSING:
                    _unset_path(doc, path)
                    _set_path(doc, arg, curv)
            elif op == "$currentDate":
                _set_path(doc, path, datetime.utcnow())
            elif op == "$push":
                arr = [] if curv is _MISSING or curv is None else curv
                if not isinstance(arr, list):
                    raise ValueError(f"The field '{path}' must be an array but is of type {type(arr).__name__}")
                if isinstance(arg, dict) and "$each" in arg:
                    items = copy.deepcopy(list(arg["$each"]))
                    pos = arg.get("$position")
                    if pos is None:
                        arr.extend(items)
                    else:
                        arr[pos:pos] = items
                    if "$sort" in arg:
                        srt = arg["$sort"]
                        if isinstance(srt, dict):
                            for sk, sd in reversed(list(srt.items())):
                                arr.sort(key=lambda d, sk=sk: _sort_key((_get_path(d, sk) or [None])[0]), reverse=sd < 0)
                        else:
                            arr.sort(key=_sort_key, reverse=srt < 0)
                    if "$slice" in arg:
                        n = arg["$slice"]
                        arr = arr[:n] if n >= 0 else arr[n:]
                else:
                    arr.append(copy.deepcopy(arg))
                _set_path(doc, path, arr)
            elif op == "$addToSet":
                arr = [] if curv is _MISSING or curv is None else curv
                items = arg["$each"] if isinstance(arg, dict) and "$each" in arg else [arg]
                for it in items:
                    if not any(_eq(x, it) for x in arr):
                        arr.append(copy.deepcopy(it))
                _set_path(doc, path, arr)
            elif op == "$pull":
                if isinstance(curv, list):
                    if _is_operator_dict(arg):
                        keep = [x for x in curv if not _match_operators([x], arg)]
                    elif isinstance(arg, dict):
                        keep = [x for x in curv if not (isinstance(x, dict) and _match_filter(x, arg))]
                    else:
                        keep = [x for x in curv if not _eq(x, arg)]
                    _set_path(doc, path, keep)
            elif op == "$pullAll":
                if isinstance(curv, list):
                    _set_path(doc, path, [x for x in curv if not any(_eq(x, a) for a in arg)])
            elif op == "$pop":
                if isinstance(curv, list) and curv:
                    _set_path(doc, path, curv[:-1] if arg >= 0 else curv[1:])
            else:
                raise UnsupportedOperationError(f"Update operator {op} is not supported by the PostgreSQL backend")
    return doc != before


# ---------------------------------------------------------------------------
# Aggregation (in Python over the matched documents)
# ---------------------------------------------------------------------------
def _eval(expr: Any, doc: Any, root: Any = None, vars_: Optional[Dict[str, Any]] = None) -> Any:
    """Evaluate an aggregation expression against ``doc``."""
    vars_ = vars_ or {}
    if root is None:
        root = doc
    if isinstance(expr, str):
        if expr.startswith("$$"):
            name, _, rest = expr[2:].partition(".")
            if name in vars_:
                base = vars_[name]
            elif name == "ROOT":
                base = root
            elif name == "CURRENT":
                base = doc
            else:
                base = None
            if rest and isinstance(base, (dict, list)):
                vals = _get_path(base, rest)
                return vals[0] if vals else None
            return base
        if expr.startswith("$"):
            vals = _get_path(doc, expr[1:]) if isinstance(doc, (dict, list)) else []
            return vals[0] if vals else None
        return expr
    if isinstance(expr, list):
        return [_eval(e, doc, root, vars_) for e in expr]
    if not isinstance(expr, dict):
        return expr
    if len(expr) == 1:
        (op, arg), = expr.items()
        if op.startswith("$"):
            return _eval_op(op, arg, doc, root, vars_)
    return {k: _eval(v, doc, root, vars_) for k, v in expr.items()}


def _args(arg: Any, doc: Any, root: Any, vars_: Dict[str, Any]) -> List[Any]:
    if isinstance(arg, list):
        return [_eval(a, doc, root, vars_) for a in arg]
    return [_eval(arg, doc, root, vars_)]


def _eval_op(op: str, arg: Any, doc: Any, root: Any, vars_: Dict[str, Any]) -> Any:  # noqa: C901
    ev = lambda e: _eval(e, doc, root, vars_)  # noqa: E731
    if op == "$literal":
        return arg
    if op == "$cond":
        if isinstance(arg, dict):
            c, t, f = arg["if"], arg["then"], arg["else"]
        else:
            c, t, f = arg
        return ev(t) if _truthy(ev(c)) else ev(f)
    if op == "$ifNull":
        for a in arg[:-1]:
            v = ev(a)
            if v is not None:
                return v
        return ev(arg[-1])
    if op == "$switch":
        for br in arg["branches"]:
            if _truthy(ev(br["case"])):
                return ev(br["then"])
        return ev(arg["default"]) if "default" in arg else None
    if op in ("$eq", "$ne", "$gt", "$gte", "$lt", "$lte"):
        a, b = _args(arg, doc, root, vars_)
        if op == "$eq":
            return _eq(a, b)
        if op == "$ne":
            return not _eq(a, b)
        r = _cmp(a, b)
        return {"$gt": r > 0, "$gte": r >= 0, "$lt": r < 0, "$lte": r <= 0}[op]
    if op == "$and":
        return all(_truthy(v) for v in _args(arg, doc, root, vars_))
    if op == "$or":
        return any(_truthy(v) for v in _args(arg, doc, root, vars_))
    if op == "$not":
        return not _truthy(_args(arg, doc, root, vars_)[0])
    if op == "$add":
        vals = _args(arg, doc, root, vars_)
        if any(isinstance(v, datetime) for v in vals):
            base = next(v for v in vals if isinstance(v, datetime))
            return base + timedelta(milliseconds=sum(v for v in vals if isinstance(v, (int, float))))
        return None if any(v is None for v in vals) else sum(vals)
    if op == "$subtract":
        a, b = _args(arg, doc, root, vars_)
        if a is None or b is None:
            return None
        if isinstance(a, datetime) and isinstance(b, datetime):
            return int((a - b).total_seconds() * 1000)
        return a - b
    if op == "$multiply":
        vals = _args(arg, doc, root, vars_)
        out = 1
        for v in vals:
            if v is None:
                return None
            out *= v
        return out
    if op == "$divide":
        a, b = _args(arg, doc, root, vars_)
        return None if a is None or b in (None, 0) else a / b
    if op in ("$sum", "$avg", "$max", "$min"):
        return _reduce(op, list(_flatten(_args(arg, doc, root, vars_))))
    if op == "$size":
        v = ev(arg if not isinstance(arg, list) else arg[0])
        return len(v) if isinstance(v, list) else None
    if op == "$arrayElemAt":
        a, i = _args(arg, doc, root, vars_)
        if not isinstance(a, list):
            return None
        try:
            return a[i]
        except IndexError:
            return None
    if op in ("$first", "$last"):
        a = ev(arg[0] if isinstance(arg, list) else arg)
        return (a[0] if op == "$first" else a[-1]) if isinstance(a, list) and a else None
    if op == "$range":
        a = _args(arg, doc, root, vars_)
        start, end = a[0], a[1]
        step = a[2] if len(a) > 2 else 1
        return list(range(int(start), int(end), int(step)))
    if op == "$map":
        src = ev(arg["input"])
        var = arg.get("as", "this")
        if not isinstance(src, list):
            return None
        return [_eval(arg["in"], doc, root, {**vars_, var: item}) for item in src]
    if op == "$filter":
        src = ev(arg["input"])
        var = arg.get("as", "this")
        if not isinstance(src, list):
            return None
        return [i for i in src if _truthy(_eval(arg["cond"], doc, root, {**vars_, var: i}))]
    if op == "$let":
        new_vars = {**vars_, **{k: ev(v) for k, v in arg["vars"].items()}}
        return _eval(arg["in"], doc, root, new_vars)
    if op == "$dateToString":
        d = ev(arg["date"])
        if not isinstance(d, datetime):
            return arg.get("onNull")
        fmt = arg.get("format", "%Y-%m-%dT%H:%M:%S.%LZ").replace("%L", f"{d.microsecond // 1000:03d}")
        return d.strftime(fmt)
    if op == "$concat":
        vals = _args(arg, doc, root, vars_)
        return None if any(v is None for v in vals) else "".join(str(v) for v in vals)
    if op == "$toString":
        v = ev(arg)
        return None if v is None else str(v)
    if op == "$toLower":
        v = ev(arg)
        return "" if v is None else str(v).lower()
    if op == "$toUpper":
        v = ev(arg)
        return "" if v is None else str(v).upper()
    if op == "$in":
        a, b = _args(arg, doc, root, vars_)
        return isinstance(b, list) and any(_eq(a, x) for x in b)
    if op == "$isArray":
        return isinstance(ev(arg[0] if isinstance(arg, list) else arg), list)
    if op == "$concatArrays":
        out: List[Any] = []
        for v in _args(arg, doc, root, vars_):
            if v is None:
                return None
            out.extend(v)
        return out
    if op == "$slice":
        a = _args(arg, doc, root, vars_)
        arr = a[0]
        if len(a) == 2:
            return arr[: a[1]] if a[1] >= 0 else arr[a[1]:]
        return arr[a[1]: a[1] + a[2]]
    if op == "$abs":
        v = ev(arg)
        return None if v is None else abs(v)
    if op == "$round":
        a = _args(arg, doc, root, vars_)
        return None if a[0] is None else round(a[0], a[1] if len(a) > 1 else 0)
    if op == "$mergeObjects":
        out2: Dict[str, Any] = {}
        for v in _args(arg, doc, root, vars_):
            if isinstance(v, dict):
                out2.update(v)
        return out2
    if op == "$objectToArray":
        v = ev(arg)
        return [{"k": k, "v": x} for k, x in v.items()] if isinstance(v, dict) else None
    raise UnsupportedOperationError(f"Aggregation expression {op} is not supported by the PostgreSQL backend")


def _truthy(v: Any) -> bool:
    return not (v is None or v is False or v == 0 or v is _MISSING)


def _flatten(vals: Iterable[Any]) -> Iterator[Any]:
    for v in vals:
        if isinstance(v, list):
            yield from _flatten(v)
        else:
            yield v


def _reduce(op: str, vals: List[Any]) -> Any:
    nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if op == "$sum":
        return sum(nums) if nums else 0
    if op == "$avg":
        return (sum(nums) / len(nums)) if nums else None
    present = [v for v in vals if v is not None]
    if op == "$max":
        return functools.reduce(lambda a, b: a if _cmp(a, b) >= 0 else b, present) if present else None
    return functools.reduce(lambda a, b: a if _cmp(a, b) <= 0 else b, present) if present else None


def _run_group(docs: List[Dict[str, Any]], spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    id_expr = spec.get("_id")
    groups: Dict[str, Tuple[Any, List[Dict[str, Any]]]] = {}
    order: List[str] = []
    for d in docs:
        gid = _eval(id_expr, d)
        key = _dumps(gid)
        if key not in groups:
            groups[key] = (gid, [])
            order.append(key)
        groups[key][1].append(d)
    out: List[Dict[str, Any]] = []
    for key in order:
        gid, members = groups[key]
        row: Dict[str, Any] = {"_id": gid}
        for field, acc in spec.items():
            if field == "_id":
                continue
            (aop, aexpr), = acc.items()
            if aop == "$sum":
                row[field] = _reduce("$sum", [_eval(aexpr, m) for m in members])
            elif aop in ("$avg", "$max", "$min"):
                row[field] = _reduce(aop, [_eval(aexpr, m) for m in members])
            elif aop == "$push":
                row[field] = [_eval(aexpr, m) for m in members]
            elif aop == "$addToSet":
                seen: List[Any] = []
                for m in members:
                    v = _eval(aexpr, m)
                    if not any(_eq(v, s) for s in seen):
                        seen.append(v)
                row[field] = seen
            elif aop == "$first":
                row[field] = _eval(aexpr, members[0])
            elif aop == "$last":
                row[field] = _eval(aexpr, members[-1])
            elif aop == "$count":
                row[field] = len(members)
            else:
                raise UnsupportedOperationError(f"$group accumulator {aop} is not supported by the PostgreSQL backend")
        out.append(row)
    return out


def _run_project(doc: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    include_mode = any(v not in (0, False) for k, v in spec.items() if k != "_id")
    if not include_mode:
        return _project(doc, {k: 0 for k, v in spec.items() if v in (0, False)})
    out: Dict[str, Any] = {}
    if spec.get("_id", 1) not in (0, False) and "_id" in doc:
        out["_id"] = doc["_id"]
    for field, v in spec.items():
        if field == "_id":
            continue
        if v in (1, True):
            vals = _get_path(doc, field)
            if vals:
                _set_path(out, field, copy.deepcopy(vals[0]))
        elif v in (0, False):
            continue
        else:
            _set_path(out, field, _eval(v, doc))
    return out


def _run_pipeline(docs: List[Dict[str, Any]], pipeline: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for stage in pipeline:
        (name, spec), = stage.items()
        if name == "$match":
            docs = [d for d in docs if _match_filter(d, spec)]
        elif name == "$group":
            docs = _run_group(docs, spec)
        elif name == "$sort":
            for key, direction in reversed(list(spec.items())):
                docs = sorted(docs, key=lambda d, k=key: _sort_key((_get_path(d, k) or [None])[0]), reverse=direction < 0)
        elif name == "$limit":
            docs = docs[:spec]
        elif name == "$skip":
            docs = docs[spec:]
        elif name == "$project":
            docs = [_run_project(d, spec) for d in docs]
        elif name in ("$addFields", "$set"):
            new_docs = []
            for d in docs:
                nd = copy.deepcopy(d)
                for f, e in spec.items():
                    _set_path(nd, f, _eval(e, d))
                new_docs.append(nd)
            docs = new_docs
        elif name == "$unset":
            fields = [spec] if isinstance(spec, str) else spec
            docs = [_project(d, {f: 0 for f in fields}) for d in docs]
        elif name == "$unwind":
            path = spec if isinstance(spec, str) else spec["path"]
            keep_empty = isinstance(spec, dict) and spec.get("preserveNullAndEmptyArrays", False)
            idx_field = spec.get("includeArrayIndex") if isinstance(spec, dict) else None
            field = path.lstrip("$")
            out = []
            for d in docs:
                vals = _get_path(d, field)
                arr = vals[0] if vals else None
                if isinstance(arr, list) and arr:
                    for i, item in enumerate(arr):
                        nd = copy.deepcopy(d)
                        _set_path(nd, field, item)
                        if idx_field:
                            nd[idx_field] = i
                        out.append(nd)
                elif arr is not None and not isinstance(arr, list):
                    out.append(d)
                elif keep_empty:
                    nd = copy.deepcopy(d)
                    _unset_path(nd, field)
                    out.append(nd)
            docs = out
        elif name == "$count":
            docs = [{spec: len(docs)}]
        elif name in ("$replaceRoot", "$replaceWith"):
            expr = spec["newRoot"] if name == "$replaceRoot" else spec
            docs = [_eval(expr, d) for d in docs]
        elif name == "$sortByCount":
            docs = _run_group(docs, {"_id": spec, "count": {"$sum": 1}})
            docs.sort(key=lambda d: d["count"], reverse=True)
        else:
            raise UnsupportedOperationError(f"Pipeline stage {name} is not supported by the PostgreSQL backend")
    return docs


# ---------------------------------------------------------------------------
# Result objects (pymongo look-alikes)
# ---------------------------------------------------------------------------
class InsertOneResult:
    def __init__(self, inserted_id: Any):
        self.inserted_id = inserted_id
        self.acknowledged = True


class InsertManyResult:
    def __init__(self, inserted_ids: List[Any]):
        self.inserted_ids = inserted_ids
        self.acknowledged = True


class UpdateResult:
    def __init__(self, matched: int, modified: int, upserted_id: Any = None):
        self.matched_count = matched
        self.modified_count = modified
        self.upserted_id = upserted_id
        self.acknowledged = True


class DeleteResult:
    def __init__(self, deleted: int):
        self.deleted_count = deleted
        self.acknowledged = True


class BulkWriteResult:
    def __init__(self, matched: int, modified: int, deleted: int, inserted: int, upserted: int):
        self.matched_count = matched
        self.modified_count = modified
        self.deleted_count = deleted
        self.inserted_count = inserted
        self.upserted_count = upserted
        self.acknowledged = True


# ---------------------------------------------------------------------------
# Cursor
# ---------------------------------------------------------------------------
class PgCursor:
    """Lazy cursor with ``sort`` / ``limit`` / ``skip`` chaining."""

    def __init__(self, collection: "PgCollection", flt: Optional[Dict[str, Any]], projection: Optional[Dict[str, Any]]):
        self._col = collection
        self._filter = flt or {}
        self._projection = projection
        self._sort: List[Tuple[str, int]] = []
        self._limit = 0
        self._skip = 0
        self._rows: Optional[List[Dict[str, Any]]] = None
        self._pos = 0

    def sort(self, key_or_list: Any, direction: Optional[int] = None) -> "PgCursor":
        if isinstance(key_or_list, str):
            self._sort = [(key_or_list, direction if direction is not None else 1)]
        else:
            self._sort = [(k, d) for k, d in key_or_list]
        return self

    def limit(self, n: int) -> "PgCursor":
        self._limit = int(n)
        return self

    def skip(self, n: int) -> "PgCursor":
        self._skip = int(n)
        return self

    def batch_size(self, _n: int) -> "PgCursor":
        return self

    def hint(self, _h: Any) -> "PgCursor":
        return self

    def _load(self) -> List[Dict[str, Any]]:
        if self._rows is None:
            docs = self._col._select(self._filter)
            for key, direction in reversed(self._sort):
                docs.sort(key=lambda d, k=key: _sort_key((_get_path(d, k) or [None])[0]), reverse=direction < 0)
            if self._skip:
                docs = docs[self._skip:]
            if self._limit:
                docs = docs[: abs(self._limit)]
            self._rows = [_project(d, self._projection) for d in docs]
        return self._rows

    def distinct(self, key: str) -> List[Any]:
        seen: List[Any] = []
        for d in self._col._select(self._filter):
            for v in _get_path(d, key):
                for item in (v if isinstance(v, list) else [v]):
                    if not any(_eq(item, s) for s in seen):
                        seen.append(item)
        return seen

    def count(self) -> int:  # deprecated pymongo API, kept for compatibility
        return len(self._load())

    def __iter__(self) -> "PgCursor":
        return self

    def __next__(self) -> Dict[str, Any]:
        rows = self._load()
        if self._pos >= len(rows):
            raise StopIteration
        row = rows[self._pos]
        self._pos += 1
        return row

    def __getitem__(self, idx: Any) -> Any:
        rows = self._load()
        return rows[idx]

    def close(self) -> None:
        self._rows = None

    def __enter__(self) -> "PgCursor":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Database / pool
# ---------------------------------------------------------------------------
_IDENT_RE = re.compile(r"[^A-Za-z0-9_]")


def _table_name(collection: str) -> str:
    name = _IDENT_RE.sub("_", collection)
    if len(name) > 55 or name != collection:
        name = f"{name[:40]}_{hashlib.sha256(collection.encode()).hexdigest()[:8]}"
    return name


def _mask(conninfo: str) -> str:
    return re.sub(r"(password=)(\S+|'[^']*')", r"\1***", conninfo)


class PgDatabase:
    """A PostgreSQL schema acting as a Mongo database."""

    def __init__(
        self,
        conninfo: str,
        schema: str = "public",
        min_size: int = 1,
        max_size: int = 10,
        connect_timeout: int = 10,
        password_provider=None,
    ):
        self.conninfo = conninfo
        # Callable returning a fresh password per login (Lakebase OAuth tokens).
        self._password_provider = password_provider
        self.schema = schema
        self.name = schema
        self._connect_timeout = connect_timeout
        self._ensured: set = set()
        self._lock = threading.Lock()
        self._ddl_lock = threading.RLock()
        self._schema_ready = False
        self._min_size = min_size
        self._max_size = max_size
        self.pool: Optional[ConnectionPool] = None
        self._opened = False
        logger.info("PostgreSQL store configured: %s schema=%s pool=%d-%d", _mask(conninfo), schema, min_size, max_size)

    # -- connection management ---------------------------------------------
    def _open(self) -> None:
        if self._opened:
            return
        with self._lock:
            if self._opened:
                return
            pool = ConnectionPool(
                self.conninfo,
                connection_class=_connection_class(self._password_provider),
                min_size=self._min_size,
                max_size=self._max_size,
                timeout=self._connect_timeout,
                open=False,
                check=ConnectionPool.check_connection,
                kwargs={"connect_timeout": self._connect_timeout, "application_name": "seal-eval-platform"},
                name="seal-pg",
            )
            try:
                pool.open(wait=True, timeout=self._connect_timeout)
            except Exception as exc:  # PoolTimeout, psycopg.Error, or token minting failure
                pool.close()
                raise self._connection_error(exc) from exc
            self.pool = pool
            self._opened = True
            logger.info("PostgreSQL connection pool opened")

    def _connection_error(self, exc: BaseException) -> DatabaseConnectionError:
        msg = (
            f"Cannot connect to PostgreSQL ({_mask(self.conninfo)}): {exc}. "
            "Check POSTGRES_HOST/PORT/USER/PASSWORD/DB (or POSTGRES_URL) in .env and that the "
            "server is running (scripts/setup_postgres.sh start)."
        )
        logger.error(msg)
        return DatabaseConnectionError(msg)

    def connection(self):
        """Context manager yielding a pooled connection (commit/rollback automatic)."""
        self._open()
        return _ConnCtx(self)

    def ping(self) -> bool:
        try:
            with self.connection() as conn:
                conn.execute("SELECT 1")
            return True
        except DatabaseError as exc:
            logger.error("PostgreSQL ping failed: %s", exc)
            return False

    def close(self) -> None:
        if self._opened:
            self.pool.close()
            self.pool = None
            self._opened = False
            logger.info("PostgreSQL connection pool closed")

    # -- schema -------------------------------------------------------------
    def _ensure_schema(self, conn: psycopg.Connection) -> None:
        if self._schema_ready:
            return
        try:
            conn.execute(sql.Composed([sql.SQL("CREATE SCHEMA IF NOT EXISTS "), sql.Identifier(self.schema)]))
            conn.commit()
        except psycopg.errors.InsufficientPrivilege as exc:
            conn.rollback()
            raise DatabaseError(
                f"User lacks permission to create schema '{self.schema}'. Create it manually "
                f"(CREATE SCHEMA {self.schema};) or set POSTGRES_SCHEMA to an existing schema."
            ) from exc
        self._schema_ready = True

    def ensure_table(self, collection: str) -> sql.Identifier:
        table = _table_name(collection)
        if table in self._ensured:
            return sql.Identifier(self.schema, table)
        with self._ddl_lock:
            if table not in self._ensured:
                try:
                    with self.connection() as conn:
                        self._ensure_schema(conn)
                        conn.execute(
                            sql.Composed([
                                sql.SQL("CREATE TABLE IF NOT EXISTS "),
                                sql.Identifier(self.schema, table),
                                sql.SQL(" (_id text PRIMARY KEY, doc jsonb NOT NULL)"),
                            ])
                        )
                        conn.execute(
                            sql.Composed([
                                sql.SQL("CREATE INDEX IF NOT EXISTS "),
                                sql.Identifier(f"{table}_doc_gin"),
                                sql.SQL(" ON "),
                                sql.Identifier(self.schema, table),
                                sql.SQL(" USING gin (doc jsonb_path_ops)"),
                            ])
                        )
                except (psycopg.errors.UniqueViolation, psycopg.errors.DuplicateTable):
                    logger.debug("Table %s created concurrently by another process", table)  # benign race
                self._ensured.add(table)
        logger.debug("Ensured table %s.%s for collection %s", self.schema, table, collection)
        return sql.Identifier(self.schema, table)

    # -- Mongo-like API -----------------------------------------------------
    def get_collection(self, name: str) -> "PgCollection":
        return PgCollection(self, name)

    def __getitem__(self, name: str) -> "PgCollection":
        return self.get_collection(name)

    def __getattr__(self, name: str) -> "PgCollection":
        if name.startswith("_"):
            raise AttributeError(name)
        return self.get_collection(name)

    def list_collection_names(self) -> List[str]:
        with self.connection() as conn:
            self._ensure_schema(conn)
            rows = conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (self.schema,)
            ).fetchall()
        return sorted(r[0] for r in rows if r[0] != "fs_files")

    def drop_collection(self, name: str) -> None:
        table = _table_name(name)
        with self.connection() as conn:
            conn.execute(sql.Composed([sql.SQL("DROP TABLE IF EXISTS "), sql.Identifier(self.schema, table)]))
        self._ensured.discard(table)


def _connection_class(password_provider):
    """psycopg Connection class that injects a fresh password on every new login."""
    if password_provider is None:
        return psycopg.Connection

    class _TokenConnection(psycopg.Connection):
        @classmethod
        def connect(cls, conninfo: str = "", **kwargs):
            kwargs["password"] = password_provider()
            return super().connect(conninfo, **kwargs)

    return _TokenConnection


class _ConnCtx:
    """Wraps pool.connection() and converts psycopg connection errors."""

    def __init__(self, db: PgDatabase):
        self._db = db
        self._cm = db.pool.connection()

    def __enter__(self) -> psycopg.Connection:
        try:
            return self._cm.__enter__()
        except PoolTimeout as exc:
            raise self._db._connection_error(exc) from exc
        except psycopg.OperationalError as exc:
            raise self._db._connection_error(exc) from exc

    def __exit__(self, exc_type, exc, tb):
        try:
            return self._cm.__exit__(exc_type, exc, tb)
        finally:
            if exc is not None and isinstance(exc, psycopg.OperationalError):
                logger.error("PostgreSQL operational error: %s", exc)


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------
class PgCollection:
    def __init__(self, db: PgDatabase, name: str):
        self._db = db
        self.name = name
        self.database = db
        self._tbl: Optional[sql.Identifier] = None

    def __repr__(self) -> str:
        return f"PgCollection({self._db.schema}.{self.name})"

    @property
    def table(self) -> sql.Identifier:
        if self._tbl is None:
            self._tbl = self._db.ensure_table(self.name)
        return self._tbl

    # -- low-level ----------------------------------------------------------
    def _where(self, flt: Optional[Dict[str, Any]]) -> Tuple[sql.Composable, List[Any]]:
        id_key, pairs = _pushdown(flt)
        clauses: List[sql.Composable] = []
        params: List[Any] = []
        if id_key is not None:
            clauses.append(sql.SQL("_id = %s"))
            params.append(id_key)
        for eq_json, in_json in pairs:
            clauses.append(sql.SQL("(doc @> %s::jsonb OR doc @> %s::jsonb)"))
            params.extend([eq_json, in_json])
        if not clauses:
            return sql.SQL("TRUE"), params
        return sql.SQL(" AND ").join(clauses), params

    def _select(self, flt: Optional[Dict[str, Any]], lock: bool = False, conn: Optional[psycopg.Connection] = None,
                limit: Optional[int] = None) -> List[Dict[str, Any]]:
        where, params = self._where(flt)
        parts: List[sql.Composable] = [sql.SQL("SELECT doc FROM "), self.table, sql.SQL(" WHERE "), where]
        if lock:
            parts.append(sql.SQL(" FOR UPDATE"))
        q = sql.Composed(parts)
        out: List[Dict[str, Any]] = []
        try:
            if conn is not None:
                cur = conn.execute(q, params)
                rows = cur.fetchall() if limit is None else None
                it = rows if rows is not None else cur
                for (raw,) in it:
                    d = _decode(raw)
                    if _match_filter(d, flt):
                        out.append(d)
                        if limit is not None and len(out) >= limit:
                            break
                return out
            with self._db.connection() as c:
                cur = c.execute(q, params)
                for (raw,) in cur:
                    d = _decode(raw)
                    if _match_filter(d, flt):
                        out.append(d)
                        if limit is not None and len(out) >= limit:
                            break
            return out
        except psycopg.errors.UndefinedTable:
            self._db._ensured.discard(_table_name(self.name))
            self._tbl = None
            return []
        except psycopg.Error as exc:
            self._raise(exc, "read")

    def _raise(self, exc: psycopg.Error, action: str):
        if isinstance(exc, psycopg.errors.UniqueViolation):
            raise DuplicateKeyError(f"Duplicate _id in collection '{self.name}': {exc}") from exc
        if isinstance(exc, psycopg.OperationalError):
            raise self._db._connection_error(exc) from exc
        logger.exception("PostgreSQL %s failed on collection %s", action, self.name)
        raise DatabaseError(f"PostgreSQL {action} failed on collection '{self.name}': {exc}") from exc

    # -- reads --------------------------------------------------------------
    def find(self, filter: Optional[Dict[str, Any]] = None, projection: Optional[Dict[str, Any]] = None,
             sort: Optional[List[Tuple[str, int]]] = None, limit: int = 0, skip: int = 0, **_: Any) -> PgCursor:
        cur = PgCursor(self, filter, projection)
        if sort:
            cur.sort(sort)
        if limit:
            cur.limit(limit)
        if skip:
            cur.skip(skip)
        return cur

    def find_one(self, filter: Any = None, projection: Optional[Dict[str, Any]] = None,
                 sort: Optional[List[Tuple[str, int]]] = None, **_: Any) -> Optional[Dict[str, Any]]:
        if filter is not None and not isinstance(filter, dict):  # find_one(ObjectId)
            filter = {"_id": filter}
        cur = self.find(filter, projection, sort=sort, limit=1)
        for d in cur:
            return d
        return None

    def count_documents(self, filter: Optional[Dict[str, Any]] = None, **_: Any) -> int:
        return len(self._select(filter))

    def estimated_document_count(self) -> int:
        try:
            with self._db.connection() as c:
                return c.execute(sql.Composed([sql.SQL("SELECT count(*) FROM "), self.table])).fetchone()[0]
        except psycopg.Error as exc:
            self._raise(exc, "count")

    def distinct(self, key: str, filter: Optional[Dict[str, Any]] = None) -> List[Any]:
        return PgCursor(self, filter, None).distinct(key)

    def aggregate(self, pipeline: Sequence[Dict[str, Any]], **_: Any) -> PgCursor:
        pipeline = list(pipeline)
        # Narrow the input with a leading $match (also pushed down to SQL).
        first = pipeline[0].get("$match") if pipeline and "$match" in pipeline[0] else None
        docs = self._select(first)
        rest = pipeline[1:] if first is not None else pipeline
        result = _run_pipeline(docs, rest)
        cur = PgCursor(self, None, None)
        cur._rows = result
        return cur

    # -- writes -------------------------------------------------------------
    def _insert(self, conn: psycopg.Connection, doc: Dict[str, Any]) -> Any:
        if "_id" not in doc:
            doc["_id"] = ObjectId()
        conn.execute(
            sql.Composed([sql.SQL("INSERT INTO "), self.table, sql.SQL(" (_id, doc) VALUES (%s, %s::jsonb)")]),
            (_id_key(doc["_id"]), _dumps(doc)),
        )
        return doc["_id"]

    def insert_one(self, document: Dict[str, Any], **_: Any) -> InsertOneResult:
        try:
            with self._db.connection() as conn:
                _id = self._insert(conn, document)
        except psycopg.Error as exc:
            self._raise(exc, "insert")
        return InsertOneResult(_id)

    def insert_many(self, documents: Iterable[Dict[str, Any]], ordered: bool = True, **_: Any) -> InsertManyResult:
        ids: List[Any] = []
        try:
            with self._db.connection() as conn:
                for d in documents:
                    ids.append(self._insert(conn, d))
        except psycopg.Error as exc:
            self._raise(exc, "insert")
        return InsertManyResult(ids)

    def _write(self, conn: psycopg.Connection, doc: Dict[str, Any]) -> None:
        conn.execute(
            sql.Composed([sql.SQL("UPDATE "), self.table, sql.SQL(" SET doc = %s::jsonb WHERE _id = %s")]),
            (_dumps(doc), _id_key(doc["_id"])),
        )

    def _update(self, conn: psycopg.Connection, flt: Dict[str, Any], update: Dict[str, Any], upsert: bool,
                multi: bool) -> UpdateResult:
        docs = self._select(flt, lock=True, conn=conn, limit=None if multi else 1)
        if not multi:
            docs = docs[:1]
        modified = 0
        for d in docs:
            if _apply_update(d, update):
                self._write(conn, d)
                modified += 1
        if docs:
            return UpdateResult(len(docs), modified)
        if not upsert:
            return UpdateResult(0, 0)
        new_doc: Dict[str, Any] = {}
        for k, v in (flt or {}).items():  # seed equality fields from filter
            if not k.startswith("$") and not _is_operator_dict(v) and not isinstance(v, re.Pattern):
                _set_path(new_doc, k, copy.deepcopy(v))
            elif _is_operator_dict(v) and "$eq" in v:
                _set_path(new_doc, k, copy.deepcopy(v["$eq"]))
        _apply_update(new_doc, update, inserting=True)
        _id = self._insert(conn, new_doc)
        return UpdateResult(0, 0, _id)

    def _run_update(self, flt, update, upsert, multi) -> UpdateResult:
        for attempt in (1, 2):
            try:
                with self._db.connection() as conn:
                    return self._update(conn, flt or {}, update, upsert, multi)
            except psycopg.errors.UniqueViolation as exc:
                if attempt == 1 and upsert:  # concurrent upsert race: retry as update
                    logger.debug("Upsert race on %s, retrying", self.name)
                    continue
                self._raise(exc, "update")
            except psycopg.Error as exc:
                self._raise(exc, "update")
        raise DatabaseError("unreachable")  # pragma: no cover

    def update_one(self, filter: Dict[str, Any], update: Dict[str, Any], upsert: bool = False, **_: Any) -> UpdateResult:
        return self._run_update(filter, update, upsert, multi=False)

    def update_many(self, filter: Dict[str, Any], update: Dict[str, Any], upsert: bool = False, **_: Any) -> UpdateResult:
        return self._run_update(filter, update, upsert, multi=True)

    def replace_one(self, filter: Dict[str, Any], replacement: Dict[str, Any], upsert: bool = False, **_: Any) -> UpdateResult:
        if any(k.startswith("$") for k in replacement):
            raise ValueError("replacement can not include $ operators")
        try:
            with self._db.connection() as conn:
                docs = self._select(filter or {}, lock=True, conn=conn, limit=1)
                if docs:
                    new = copy.deepcopy(replacement)
                    new["_id"] = docs[0]["_id"]
                    self._write(conn, new)
                    return UpdateResult(1, 1)
                if not upsert:
                    return UpdateResult(0, 0)
                new = copy.deepcopy(replacement)
                _id = self._insert(conn, new)
                return UpdateResult(0, 0, _id)
        except psycopg.Error as exc:
            self._raise(exc, "replace")

    def find_one_and_update(self, filter: Dict[str, Any], update: Dict[str, Any], projection: Optional[Dict[str, Any]] = None,
                            sort: Optional[List[Tuple[str, int]]] = None, upsert: bool = False,
                            return_document: Any = False, **_: Any) -> Optional[Dict[str, Any]]:
        after = bool(return_document)  # pymongo ReturnDocument.AFTER is True
        try:
            with self._db.connection() as conn:
                docs = self._select(filter or {}, lock=True, conn=conn)
                if sort:
                    for key, direction in reversed(sort):
                        docs.sort(key=lambda d, k=key: _sort_key((_get_path(d, k) or [None])[0]), reverse=direction < 0)
                if docs:
                    doc = docs[0]
                    before = copy.deepcopy(doc)
                    if _apply_update(doc, update):
                        self._write(conn, doc)
                    return _project(doc if after else before, projection)
                if not upsert:
                    return None
                new_doc: Dict[str, Any] = {}
                for k, v in (filter or {}).items():
                    if not k.startswith("$") and not _is_operator_dict(v):
                        _set_path(new_doc, k, copy.deepcopy(v))
                _apply_update(new_doc, update, inserting=True)
                self._insert(conn, new_doc)
                return _project(new_doc, projection) if after else None
        except psycopg.Error as exc:
            self._raise(exc, "find_one_and_update")

    def find_one_and_delete(self, filter: Dict[str, Any], **_: Any) -> Optional[Dict[str, Any]]:
        try:
            with self._db.connection() as conn:
                docs = self._select(filter or {}, lock=True, conn=conn, limit=1)
                if not docs:
                    return None
                conn.execute(
                    sql.Composed([sql.SQL("DELETE FROM "), self.table, sql.SQL(" WHERE _id = %s")]),
                    (_id_key(docs[0]["_id"]),),
                )
                return docs[0]
        except psycopg.Error as exc:
            self._raise(exc, "delete")

    def _delete(self, flt: Optional[Dict[str, Any]], multi: bool) -> DeleteResult:
        try:
            with self._db.connection() as conn:
                docs = self._select(flt or {}, lock=True, conn=conn, limit=None if multi else 1)
                docs = docs if multi else docs[:1]
                if docs:
                    conn.execute(
                        sql.Composed([sql.SQL("DELETE FROM "), self.table, sql.SQL(" WHERE _id = ANY(%s)")]),
                        ([_id_key(d["_id"]) for d in docs],),
                    )
                return DeleteResult(len(docs))
        except psycopg.Error as exc:
            self._raise(exc, "delete")

    def delete_one(self, filter: Dict[str, Any], **_: Any) -> DeleteResult:
        return self._delete(filter, multi=False)

    def delete_many(self, filter: Optional[Dict[str, Any]] = None, **_: Any) -> DeleteResult:
        return self._delete(filter, multi=True)

    def bulk_write(self, requests: Sequence[Any], ordered: bool = True, **_: Any) -> BulkWriteResult:
        """Supports pymongo ``UpdateOne/UpdateMany/InsertOne/DeleteOne/DeleteMany/ReplaceOne``."""
        matched = modified = deleted = inserted = upserted = 0
        try:
            with self._db.connection() as conn:
                for req in requests:
                    kind = type(req).__name__
                    if kind in ("UpdateOne", "UpdateMany"):
                        r = self._update(conn, req._filter, req._doc, bool(req._upsert), kind == "UpdateMany")
                        matched += r.matched_count
                        modified += r.modified_count
                        upserted += 1 if r.upserted_id is not None else 0
                    elif kind == "InsertOne":
                        self._insert(conn, req._doc)
                        inserted += 1
                    elif kind in ("DeleteOne", "DeleteMany"):
                        docs = self._select(req._filter, lock=True, conn=conn, limit=1 if kind == "DeleteOne" else None)
                        docs = docs[:1] if kind == "DeleteOne" else docs
                        if docs:
                            conn.execute(
                                sql.Composed([sql.SQL("DELETE FROM "), self.table, sql.SQL(" WHERE _id = ANY(%s)")]),
                                ([_id_key(d["_id"]) for d in docs],),
                            )
                        deleted += len(docs)
                    elif kind == "ReplaceOne":
                        docs = self._select(req._filter, lock=True, conn=conn, limit=1)
                        if docs:
                            new = copy.deepcopy(req._doc)
                            new["_id"] = docs[0]["_id"]
                            self._write(conn, new)
                            matched += 1
                            modified += 1
                        elif req._upsert:
                            self._insert(conn, copy.deepcopy(req._doc))
                            upserted += 1
                    else:
                        raise UnsupportedOperationError(f"bulk_write request {kind} is not supported")
        except psycopg.Error as exc:
            self._raise(exc, "bulk_write")
        return BulkWriteResult(matched, modified, deleted, inserted, upserted)

    def create_index(self, keys: Any, unique: bool = False, name: Optional[str] = None, **_: Any) -> str:
        """Create a btree (or unique) expression index on top-level/dotted fields."""
        spec = [(keys, 1)] if isinstance(keys, str) else list(keys)
        cols = []
        for field, _dir in spec:
            path = "{" + ",".join(field.split(".")) + "}"
            cols.append(sql.Composed([sql.SQL("(doc #>> "), sql.Literal(path), sql.SQL(")")]))
        idx_name = name or ("ix_" + hashlib.sha256(f"{self.name}:{spec}:{unique}".encode()).hexdigest()[:16])
        try:
            with self._db.connection() as conn:
                conn.execute(
                    sql.Composed([
                        sql.SQL("CREATE "),
                        sql.SQL("UNIQUE " if unique else ""),
                        sql.SQL("INDEX IF NOT EXISTS "),
                        sql.Identifier(idx_name),
                        sql.SQL(" ON "),
                        self.table,
                        sql.SQL(" ("),
                        sql.SQL(", ").join(cols),
                        sql.SQL(")"),
                    ])
                )
        except psycopg.Error as exc:
            self._raise(exc, "create_index")
        return idx_name

    def drop(self) -> None:
        self._db.drop_collection(self.name)
        self._tbl = None


# ---------------------------------------------------------------------------
# GridFS replacement
# ---------------------------------------------------------------------------
class _PgGridOut:
    def __init__(self, data: bytes, filename: str, metadata: Dict[str, Any], file_id: ObjectId):
        self._data = data
        self._pos = 0
        self.filename = filename
        self.metadata = metadata
        self.length = len(data)
        self._id = file_id

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            out, self._pos = self._data[self._pos:], len(self._data)
        else:
            out = self._data[self._pos: self._pos + size]
            self._pos += len(out)
        return out


class PgGridFS:
    """Stores uploaded files as ``bytea`` rows (replacement for ``gridfs.GridFS``)."""

    TABLE = "fs_files"

    def __init__(self, db: PgDatabase):
        self._db = db
        self._ready = False

    def _table(self) -> sql.Identifier:
        if not self._ready:
            with self._db.connection() as conn:
                self._db._ensure_schema(conn)
                conn.execute(
                    sql.Composed([
                        sql.SQL("CREATE TABLE IF NOT EXISTS "),
                        sql.Identifier(self._db.schema, self.TABLE),
                        sql.SQL(
                            " (_id text PRIMARY KEY, filename text, metadata jsonb, "
                            "length bigint, upload_date timestamptz DEFAULT now(), content bytea NOT NULL)"
                        ),
                    ])
                )
            self._ready = True
        return sql.Identifier(self._db.schema, self.TABLE)

    def put(self, data: Any, filename: str = "", **metadata: Any) -> ObjectId:
        content = data.read() if hasattr(data, "read") else bytes(data)
        file_id = ObjectId()
        try:
            with self._db.connection() as conn:
                conn.execute(
                    sql.Composed([
                        sql.SQL("INSERT INTO "),
                        self._table(),
                        sql.SQL(" (_id, filename, metadata, length, content) VALUES (%s,%s,%s::jsonb,%s,%s)"),
                    ]),
                    (str(file_id), filename, _dumps(metadata), len(content), content),
                )
        except psycopg.OperationalError as exc:
            raise self._db._connection_error(exc) from exc
        except psycopg.Error as exc:
            logger.exception("File store put failed for %s", filename)
            raise DatabaseError(f"Could not store file '{filename}': {exc}") from exc
        logger.info("Stored file %s (%d bytes) as %s", filename, len(content), file_id)
        return file_id

    def get(self, file_id: Any) -> _PgGridOut:
        try:
            with self._db.connection() as conn:
                row = conn.execute(
                    sql.Composed([
                        sql.SQL("SELECT content, filename, metadata FROM "),
                        self._table(),
                        sql.SQL(" WHERE _id = %s"),
                    ]),
                    (str(file_id),),
                ).fetchone()
        except psycopg.OperationalError as exc:
            raise self._db._connection_error(exc) from exc
        if row is None:
            raise NoFile(f"no file in file store with _id {file_id}")
        return _PgGridOut(bytes(row[0]), row[1], _decode(row[2] or {}), ObjectId(str(file_id)))

    def delete(self, file_id: Any) -> None:
        with self._db.connection() as conn:
            conn.execute(
                sql.Composed([sql.SQL("DELETE FROM "), self._table(), sql.SQL(" WHERE _id = %s")]),
                (str(file_id),),
            )

    def exists(self, file_id: Any = None, **_: Any) -> bool:
        with self._db.connection() as conn:
            return conn.execute(
                sql.Composed([sql.SQL("SELECT 1 FROM "), self._table(), sql.SQL(" WHERE _id = %s")]),
                (str(file_id),),
            ).fetchone() is not None


# ---------------------------------------------------------------------------
# Shared instances
# ---------------------------------------------------------------------------
_registry: Dict[Tuple[str, str], PgDatabase] = {}
_registry_lock = threading.Lock()


def build_conninfo(
    url: str = "",
    host: str = "localhost",
    port: int = 5432,
    user: str = "postgres",
    password: str = "",
    dbname: str = "seal",
    sslmode: str = "prefer",
) -> str:
    if url:
        return make_conninfo(url)
    kwargs: Dict[str, Any] = {"host": host, "port": port, "user": user, "dbname": dbname, "sslmode": sslmode}
    if password:
        kwargs["password"] = password
    return make_conninfo(**kwargs)


def get_pg_database(conninfo: str, schema: str, min_size: int = 1, max_size: int = 10,
                    connect_timeout: int = 10, password_provider=None) -> PgDatabase:
    """Return the process-wide shared database for ``(conninfo, schema)``."""
    key = (conninfo, schema)
    with _registry_lock:
        db = _registry.get(key)
        if db is None:
            db = PgDatabase(conninfo, schema, min_size, max_size, connect_timeout,
                            password_provider=password_provider)
            _registry[key] = db
    return db


def database_from_config(schema: Optional[str] = None) -> PgDatabase:
    """Build/reuse the shared database from ``core.config`` (POSTGRES_* env vars)."""
    from core import config

    if config.use_lakebase:
        from core.lakebase_auth import lakebase_credentials_from_config

        creds = lakebase_credentials_from_config()
        conninfo = make_conninfo(
            host=creds.host, port=5432, user=creds.user, dbname=config.lakebase_db, sslmode="require"
        )
        return get_pg_database(
            conninfo,
            schema or config.postgres_schema,
            min_size=config.postgres_pool_min,
            max_size=config.postgres_pool_max,
            connect_timeout=config.postgres_connect_timeout,
            password_provider=creds.token,
        )

    conninfo = build_conninfo(
        url=config.postgres_url,
        host=config.postgres_host,
        port=config.postgres_port,
        user=config.postgres_user,
        password=config.postgres_password,
        dbname=config.postgres_db,
        sslmode=config.postgres_sslmode,
    )
    return get_pg_database(
        conninfo,
        schema or config.postgres_schema,
        min_size=config.postgres_pool_min,
        max_size=config.postgres_pool_max,
        connect_timeout=config.postgres_connect_timeout,
    )


def close_all() -> None:
    """Close every shared pool (registered with ``atexit``)."""
    with _registry_lock:
        for db in _registry.values():
            try:
                db.close()
            except Exception:  # pragma: no cover - best effort at shutdown
                pass


atexit.register(close_all)
