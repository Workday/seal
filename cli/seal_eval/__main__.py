"""Enables `python -m seal_eval ...` as a drop-in for the installed CLI."""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
