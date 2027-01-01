"""
database.py

Where the project's PostGIS database is.
"""

import os

DB_URL_VARIABLE = "WILDLIFE_ATLAS_DB_URL"


def database_url() -> str:
    """
    The SQLAlchemy URL from WILDLIFE_ATLAS_DB_URL.

    There is no default: this repo is public, so a working one would publish a password.

    Raises:
        RuntimeError: If the variable is unset or empty.
    """
    url = os.environ.get(DB_URL_VARIABLE)
    if not url:
        raise RuntimeError(f"Set {DB_URL_VARIABLE} to your database, e.g. postgresql+psycopg2://USER:PASSWORD@127.0.0.1:5433/wildlife_atlas")
    return url
