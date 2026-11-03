"""Spil: real-world tabletop game datasets from the BoardGameGeek XML API."""

from spil.bgg import build_sqlite, sync

__all__ = ["build_sqlite", "sync"]
__version__ = "0.1.0"
