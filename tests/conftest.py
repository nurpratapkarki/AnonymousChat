import os

import pytest


@pytest.fixture(autouse=True)
def ban_secret():
    os.environ["BAN_SECRET"] = "test-only-ban-secret"
