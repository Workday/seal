"""Tests for the PostgreSQL document store (core/pg_store.py).

Runs against a real PostgreSQL (configured via POSTGRES_* env / .env); skipped
when none is reachable.  Each test uses an isolated, throw-away schema.
"""

import os
import uuid
from datetime import datetime

import pytest
from bson import ObjectId

pg_store = pytest.importorskip("core.pg_store")
try:  # conftest stubs core.config, so read POSTGRES_* from the environment / .env directly
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _conninfo():
    env = os.getenv
    return pg_store.build_conninfo(
        url=(env("POSTGRES_URL") or env("DATABASE_URL") or ""), host=env("POSTGRES_HOST", "localhost"),
        port=int(env("POSTGRES_PORT", "5432")), user=env("POSTGRES_USER", "postgres"),
        password=env("POSTGRES_PASSWORD", ""), dbname=env("POSTGRES_DB", "seal"),
        sslmode=env("POSTGRES_SSLMODE", "prefer"),
    )


@pytest.fixture()
def db():
    schema = "t_" + uuid.uuid4().hex[:10]
    database = pg_store.PgDatabase(_conninfo(), schema, connect_timeout=3)
    if not database.ping():
        pytest.skip("PostgreSQL not reachable")
    yield database
    with database.connection() as conn:
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    database.close()


def test_insert_find_roundtrip_types(db):
    col = db["docs"]
    now = datetime(2026, 1, 2, 3, 4, 5, 123000)
    oid = ObjectId()
    res = col.insert_one({"a": 1, "when": now, "ref": oid, "nan": float("nan"), "blob": b"\x00\x01", "nested": {"x": [1, 2]}})
    got = col.find_one({"_id": res.inserted_id})
    assert got["when"] == now and got["ref"] == oid and got["blob"] == b"\x00\x01"
    assert got["nan"] != got["nan"] and got["nested"] == {"x": [1, 2]}
    assert isinstance(got["_id"], ObjectId)


def test_string_and_custom_ids_and_duplicates(db):
    col = db["docs"]
    col.insert_one({"_id": "k1", "v": 1})
    with pytest.raises(pg_store.DuplicateKeyError):
        col.insert_one({"_id": "k1", "v": 2})
    assert col.find_one({"_id": "k1"})["v"] == 1
    assert col.find_one({"_id": ObjectId()}) is None


def test_query_operators(db):
    col = db["q"]
    col.insert_many([
        {"n": 1, "tag": "a", "tags": ["x", "y"], "s": "Hello"},
        {"n": 5, "tag": "b", "tags": ["y"], "s": "world", "opt": None},
        {"n": 9, "tag": "c", "tags": [], "s": "HELLO there"},
    ])
    assert col.count_documents({"n": {"$gte": 5}}) == 2
    assert col.count_documents({"n": {"$gt": 1, "$lt": 9}}) == 1
    assert col.count_documents({"tag": {"$in": ["a", "c"]}}) == 2
    assert col.count_documents({"tag": {"$nin": ["a", "c"]}}) == 1
    assert col.count_documents({"tag": {"$ne": "a"}}) == 2
    assert col.count_documents({"tags": "y"}) == 2  # array membership
    assert col.count_documents({"tags": {"$size": 0}}) == 1
    assert col.count_documents({"opt": {"$exists": True}}) == 1
    assert col.count_documents({"opt": None}) == 3  # null or missing
    assert col.count_documents({"s": {"$regex": "^hello", "$options": "i"}}) == 2
    assert col.count_documents({"$or": [{"tag": "a"}, {"n": 9}]}) == 2
    assert col.count_documents({"$and": [{"tag": "a"}, {"n": 1}]}) == 1
    assert col.count_documents({"n": {"$gte": "a"}}) == 0  # type-bracketed compare


def test_nested_and_elem_match(db):
    col = db["nested"]
    col.insert_one({"resp": [{"q": "a", "score": 1}, {"q": "b", "score": 9}], "meta": {"user": "u1"}})
    assert col.count_documents({"meta.user": "u1"}) == 1
    assert col.count_documents({"resp.q": "b"}) == 1
    assert col.count_documents({"resp": {"$elemMatch": {"q": "b", "score": {"$gt": 5}}}}) == 1
    assert col.count_documents({"resp": {"$elemMatch": {"q": "a", "score": {"$gt": 5}}}}) == 0


def test_sort_limit_skip_projection_distinct(db):
    col = db["s"]
    col.insert_many([{"k": i, "g": "even" if i % 2 == 0 else "odd"} for i in range(6)])
    assert [d["k"] for d in col.find({}).sort("k", -1).limit(2)] == [5, 4]
    assert [d["k"] for d in col.find({}).sort([("g", 1), ("k", -1)]).skip(1).limit(2)] == [2, 0]
    p = col.find_one({"k": 3}, {"k": 1, "_id": 0})
    assert p == {"k": 3}
    assert sorted(col.find({}, {"g": 1, "_id": 0}).distinct("g")) == ["even", "odd"]
    assert sorted(col.distinct("g", {"k": {"$gt": 3}})) == ["even", "odd"]


def test_update_operators(db):
    col = db["u"]
    oid = col.insert_one({"n": 1, "arr": [1], "keep": "x"}).inserted_id
    r = col.update_one({"_id": oid}, {"$set": {"a.b": 2}, "$inc": {"n": 4}, "$push": {"arr": 2}, "$unset": {"keep": ""}})
    assert (r.matched_count, r.modified_count) == (1, 1)
    d = col.find_one({"_id": oid})
    assert d["a"] == {"b": 2} and d["n"] == 5 and d["arr"] == [1, 2] and "keep" not in d
    col.update_one({"_id": oid}, {"$push": {"arr": {"$each": [3, 4, 5], "$slice": -3}}})
    assert col.find_one({"_id": oid})["arr"] == [3, 4, 5]
    col.update_one({"_id": oid}, {"$addToSet": {"arr": 3}, "$pull": {"arr": 5}})
    assert col.find_one({"_id": oid})["arr"] == [3, 4]
    assert col.update_one({"_id": oid}, {"$set": {"n": 5}}).modified_count == 0
    assert col.update_one({"_id": ObjectId()}, {"$set": {"n": 1}}).matched_count == 0


def test_upsert_and_replace(db):
    col = db["up"]
    r = col.update_one({"k": "a"}, {"$set": {"v": 1}, "$setOnInsert": {"created": 1}}, upsert=True)
    assert r.upserted_id is not None
    col.update_one({"k": "a"}, {"$set": {"v": 2}, "$setOnInsert": {"created": 2}}, upsert=True)
    d = col.find_one({"k": "a"})
    assert d["v"] == 2 and d["created"] == 1 and col.count_documents({}) == 1
    col.replace_one({"k": "a"}, {"k": "a", "only": True}, upsert=True)
    d = col.find_one({"k": "a"})
    assert d["only"] is True and "v" not in d
    col.replace_one({"k": "z"}, {"k": "z"}, upsert=True)
    assert col.count_documents({}) == 2


def test_find_one_and_update_and_delete(db):
    col = db["f"]
    oid = col.insert_one({"s": "open"}).inserted_id
    after = col.find_one_and_update({"_id": oid}, {"$set": {"s": "done"}}, return_document=True)
    assert after["s"] == "done"
    assert col.find_one_and_update({"_id": ObjectId()}, {"$set": {"s": "x"}}) is None
    assert col.delete_one({"_id": oid}).deleted_count == 1
    assert col.delete_many({}).deleted_count == 0


def test_update_many_delete_many_bulk(db):
    from pymongo import UpdateOne
    col = db["m"]
    col.insert_many([{"g": 1, "n": 0}, {"g": 1, "n": 0}, {"g": 2, "n": 0}])
    assert col.update_many({"g": 1}, {"$set": {"n": 7}}).modified_count == 2
    oid = col.insert_one({"arr": []}).inserted_id
    col.bulk_write([UpdateOne({"_id": oid}, {"$push": {"arr": 1}}), UpdateOne({"_id": oid}, {"$push": {"arr": 2}})])
    assert col.find_one({"_id": oid})["arr"] == [1, 2]
    assert col.delete_many({"g": 1}).deleted_count == 2


def test_aggregate(db):
    col = db["agg"]
    col.insert_many([
        {"set": "A", "status": "ERROR", "d": 10, "tag": "p", "when": datetime(2026, 3, 1, 5)},
        {"set": "A", "status": "OK", "d": 20, "tag": "q", "when": datetime(2026, 3, 1, 6)},
        {"set": "B", "status": "OK", "d": 30, "tag": "p", "when": datetime(2026, 3, 2, 6)},
    ])
    rows = list(col.aggregate([
        {"$match": {"d": {"$gte": 10}}},
        {"$group": {"_id": "$set", "n": {"$sum": 1}, "errs": {"$sum": {"$cond": [{"$eq": ["$status", "ERROR"]}, 1, 0]}},
                    "avg": {"$avg": "$d"}, "mx": {"$max": "$d"}, "tags": {"$addToSet": "$tag"}, "ds": {"$push": "$d"}}},
        {"$sort": {"_id": 1}},
    ]))
    assert [r["_id"] for r in rows] == ["A", "B"]
    assert rows[0]["n"] == 2 and rows[0]["errs"] == 1 and rows[0]["avg"] == 15 and rows[0]["mx"] == 20
    assert sorted(rows[0]["tags"]) == ["p", "q"] and rows[0]["ds"] == [10, 20]
    day = list(col.aggregate([{"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$when"}}, "c": {"$sum": 1}}},
                              {"$sort": {"_id": 1}}]))
    assert day == [{"_id": "2026-03-01", "c": 2}, {"_id": "2026-03-02", "c": 1}]
    total = list(col.aggregate([{"$group": {"_id": None, "n": {"$sum": 1}}}]))
    assert total == [{"_id": None, "n": 3}]


def test_aggregate_unwind_first_latest(db):
    col = db["ev"]
    oid = col.insert_one({"response": [
        {"question": "q1", "ts": 1, "a": "old"}, {"question": "q1", "ts": 2, "a": "new"}, {"question": "q2", "ts": 1, "a": "x"}]}).inserted_id
    res = list(col.aggregate([
        {"$match": {"_id": oid}}, {"$unwind": "$response"},
        {"$sort": {"response.question": 1, "response.ts": -1}},
        {"$group": {"_id": "$response.question", "latest": {"$first": "$response"}}},
    ]))
    assert {r["_id"]: r["latest"]["a"] for r in res} == {"q1": "new", "q2": "x"}


def test_aggregate_project_map_range(db):
    col = db["pm"]
    oid = col.insert_one({"result": [{"s": 1}, {"s": 2}]}).inserted_id
    res = list(col.aggregate([
        {"$match": {"_id": oid}},
        {"$project": {"runs": {"$map": {"input": {"$range": [0, {"$size": {"$ifNull": ["$result", []]}}]},
                                         "as": "i", "in": {"idx": "$$i", "r": {"$arrayElemAt": ["$result", "$$i"]}}}}}},
    ]))
    assert res[0]["runs"] == [{"idx": 0, "r": {"s": 1}}, {"idx": 1, "r": {"s": 2}}]


def test_unsupported_operator_fails_loudly(db):
    col = db["x"]
    col.insert_one({"a": 1})
    with pytest.raises(pg_store.UnsupportedOperationError):
        list(col.find({"a": {"$weird": 1}}))


def test_unserialisable_value_rejected(db):
    with pytest.raises(TypeError):
        db["x"].insert_one({"bad": object()})


def test_gridfs_roundtrip(db):
    fs = pg_store.PgGridFS(db)
    fid = fs.put(b"hello", filename="a.txt", user="u")
    assert fs.exists(fid) and fs.get(fid).read() == b"hello" and fs.get(fid).filename == "a.txt"
    fs.delete(fid)
    assert not fs.exists(fid)
    with pytest.raises(pg_store.NoFile):
        fs.get(fid)


def test_unreachable_server_gives_clear_error():
    bad = pg_store.PgDatabase(pg_store.build_conninfo(host="127.0.0.1", port=1, user="x", password="secret", dbname="d"),
                              "s", connect_timeout=1)
    with pytest.raises(pg_store.DatabaseConnectionError) as ei:
        bad["c"].find_one({})
    assert "secret" not in str(ei.value) and "POSTGRES_HOST" in str(ei.value)
    assert bad.ping() is False


def test_list_and_drop_collections(db):
    db["one"].insert_one({"a": 1})
    db["two"].insert_one({"a": 1})
    assert {"one", "two"} <= set(db.list_collection_names())
    db["one"].drop()
    assert "one" not in db.list_collection_names()
