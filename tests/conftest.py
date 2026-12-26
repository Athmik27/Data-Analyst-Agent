from __future__ import annotations

import shutil

import pytest

from dab.config import Settings
from dab.sample_data import build_sample_db


@pytest.fixture(scope="session")
def master_db(tmp_path_factory):
    return build_sample_db(tmp_path_factory.mktemp("master") / "sample.db")


@pytest.fixture()
def db_path(master_db, tmp_path):
    """A private copy of the sample DB so tests can never affect each other."""
    dest = tmp_path / "sample.db"
    shutil.copy(master_db, dest)
    return dest


@pytest.fixture()
def settings(db_path, tmp_path) -> Settings:
    return Settings(
        provider="mock",
        db_path=db_path,
        output_dir=tmp_path / "out",
        trace_dir=tmp_path / "traces",
        max_cost_usd=5.0,
    )
