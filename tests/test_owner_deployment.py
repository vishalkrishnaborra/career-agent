import tomllib
from pathlib import Path
from uuid import uuid4

import pytest

from deploy.prepare_owner_config import owner_config


TEMPLATE = (Path(__file__).resolve().parents[1] / "cloud/wrangler.toml").read_text(encoding="utf-8")


def test_owner_config_targets_one_account_and_keeps_preview_urls_disabled():
    account, database = "a" * 32, str(uuid4())
    result = tomllib.loads(owner_config(TEMPLATE, account, database, "synthetic-owner"))
    assert result["account_id"] == account
    assert result["workers_dev"] and not result["preview_urls"]
    assert "fetch_redirect_error" in result["compatibility_flags"]
    assert result["vars"] == {"CLOUD_ORIGIN": "https://friday-cloud.synthetic-owner.workers.dev"}
    assert result["d1_databases"][0]["database_id"] == database


@pytest.mark.parametrize("subdomain", ["127.0.0.1", "example.workers.dev", "http://example", "-example", "example-"])
def test_owner_config_rejects_unscoped_origin(subdomain):
    with pytest.raises(ValueError):
        owner_config(TEMPLATE, "a" * 32, str(uuid4()), subdomain)
