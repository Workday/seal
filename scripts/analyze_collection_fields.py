#!/usr/bin/env python3
"""Analyze field datatypes and size distribution for one MongoDB collection.

Nested documents are flattened to dotted paths (lists are treated as a single
value). Sizes are BSON-encoded bytes per field value.
"""
from __future__ import annotations

import statistics
import sys
from collections import Counter, defaultdict

import bson
import certifi
from pymongo import MongoClient
from pymongo.errors import PyMongoError

# Placeholders - fill these in
MONGO_URI = "<MONGO_URI>"            # e.g. mongodb://localhost:27017
DATABASE_NAME = "<DATABASE_NAME>"
COLLECTION_NAME = "<COLLECTION_NAME>"
SAMPLE_SIZE = 1000                   # docs to analyze; None = whole collection

_WRAPPER_BYTES = len(bson.encode({"v": None}))  # overhead of {"v": <value>}


def value_size(value) -> int:
    return len(bson.encode({"v": value})) - _WRAPPER_BYTES


def flatten(doc: dict, prefix: str = ""):
    for key, value in doc.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            yield from flatten(value, f"{path}.")
        else:
            yield path, value


def percentile(sorted_vals: list[int], pct: float) -> int:
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * pct))]


def main() -> int:
    try:
        client = MongoClient(
            MONGO_URI, serverSelectionTimeoutMS=5000, tlsCAFile=certifi.where()
        )
        coll = client[DATABASE_NAME][COLLECTION_NAME]
        cursor = coll.find()
        if SAMPLE_SIZE:
            cursor = cursor.limit(SAMPLE_SIZE)

        types: dict[str, Counter] = defaultdict(Counter)
        sizes: dict[str, list[int]] = defaultdict(list)
        doc_sizes: list[int] = []
        n_docs = 0

        for doc in cursor:
            n_docs += 1
            doc_sizes.append(len(bson.encode(doc)))
            for path, value in flatten(doc):
                types[path][type(value).__name__] += 1
                sizes[path].append(value_size(value))
    except PyMongoError as e:
        print(f"Mongo error: {e}", file=sys.stderr)
        return 1

    if not n_docs:
        print("No documents found.")
        return 0

    print(f"{DATABASE_NAME}.{COLLECTION_NAME}: analyzed {n_docs} docs\n")
    header = f"{'field':<40} {'types':<30} {'present':>8} {'min':>8} {'mean':>9} {'p50':>8} {'p95':>8} {'max':>9}"
    print(header)
    print("-" * len(header))
    for path in sorted(types):
        s = sorted(sizes[path])
        type_str = ", ".join(f"{t}({c})" for t, c in types[path].most_common())
        print(
            f"{path:<40} {type_str[:30]:<30} {len(s) / n_docs:>7.0%} "
            f"{s[0]:>8} {statistics.fmean(s):>9.0f} {percentile(s, 0.5):>8} "
            f"{percentile(s, 0.95):>8} {s[-1]:>9}"
        )

    d = sorted(doc_sizes)
    print(
        f"\nWhole-document bytes: min={d[0]} mean={statistics.fmean(d):.0f} "
        f"p50={percentile(d, 0.5)} p95={percentile(d, 0.95)} max={d[-1]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
