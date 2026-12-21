#!/usr/bin/env python3
"""Check the MongoDB connection and fetch a few sample documents."""
from __future__ import annotations

import sys

import certifi
from pymongo import MongoClient
from pymongo.errors import PyMongoError
import os
# Placeholders - fill these in
endpoint = os.getenv("MONGODB_ENDPOINT", "").strip()
username = os.getenv("MONGODB_USERNAME", "").strip()
password = os.getenv("MONGODB_PASSWORD", "").strip()


MONGO_URI = f"mongodb+srv://{username}:{password}@{endpoint}/?retryWrites=true&w=majority"           # e.g. mongodb://localhost:27017
DATABASE_NAME = "seal_dev"
COLLECTION_NAME = 'generated_qna'
LIMIT = 3


def main() -> int:
    print(f"Connecting to {MONGO_URI.split('@')[-1]} (db: {DATABASE_NAME}) ...")
    try:
        client = MongoClient(
            MONGO_URI, serverSelectionTimeoutMS=5000, tlsCAFile=certifi.where()
        )
        print(client)
        client.admin.command("ping")
        print("Connection OK")

        db = client[DATABASE_NAME]
        print(f"Collections: {', '.join(sorted(db.list_collection_names())) or '-'}")

        coll = db[COLLECTION_NAME]
        print(f"\nSample from '{COLLECTION_NAME}' ({coll.estimated_document_count()} docs):")
        for doc in coll.find().limit(LIMIT):
            print(doc)
    except PyMongoError as e:
        print(f"Connection FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
