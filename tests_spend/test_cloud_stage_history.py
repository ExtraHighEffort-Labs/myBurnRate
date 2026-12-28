"""Exercise the offline staging command with freshly initialized hub databases."""
import json

import pytest

from deploy.cloud.stage_history import stage
from spend_app.db import connect, initialize
from spend_app.subscription_transfer import _ensure_store


@pytest.fixture
def hub(tmp_path):
    path = tmp_path / "hub.db"
    initialize(path)
    with connect(path) as db:
        for key, value in (
            ("accounts.v1", {"users": {"owner": {}}}),
            ("machines.v1", {"machines": {"pc": {"name": "PC", "device_id": "test-device"}}}),
        ):
            db.execute("INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,?)", (key, json.dumps(value)))
    return path


def test_stage_before_first_transfer(hub, tmp_path):
    result = stage(hub, tmp_path / "staged")
    assert result["computers"] == 1
    assert "subscription_transfer_links" not in result["rows"]
    tenant = tmp_path / "staged" / "spend.db"
    initialize(tenant)
    with connect(tenant) as db:
        state = json.loads(db.execute("SELECT value FROM app_meta WHERE key='machines.v1'").fetchone()[0])
        pc, = state["machines"].values()
        assert pc["rotation_required"] is False and "rotation_deadline" not in pc
    with connect(hub) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='subscription_transfer_links'").fetchone()


def test_stage_preserves_existing_transfer_links(hub, tmp_path):
    with connect(hub) as db:
        _ensure_store(db)
        db.execute("INSERT INTO subscription_plans(id,version) VALUES(42,1)")
        db.execute("INSERT INTO subscription_transfer_links(origin,source_id,plan_id) VALUES('example',7,42)")
    target = tmp_path / "staged"
    assert stage(hub, target)["rows"]["subscription_transfer_links"] == 1
    with connect(target / "spend.db") as db:
        assert tuple(db.execute("SELECT origin,source_id,plan_id FROM subscription_transfer_links").fetchone()) == (
            "example", 7, 42,
        )


def test_stage_still_requires_history_tables(hub, tmp_path):
    with connect(hub) as db:
        db.execute("DROP TABLE balance_samples")
    with pytest.raises(ValueError, match="Missing history table balance_samples"):
        stage(hub, tmp_path / "staged")


def test_stage_preserves_excluded_fees(hub, tmp_path):
    from spend_app.plan_service import create_plan, effective_terms, set_excluded
    from tests_spend.test_plan_management import values

    with connect(hub) as db:
        plan = create_plan(db, values())
        set_excluded(db, plan, True)
    target = tmp_path / "staged"
    assert stage(hub, target)["rows"]["subscription_exclusions"] == 1
    with connect(target / "spend.db") as db:
        assert not effective_terms(db)
        assert db.execute("SELECT count(*) FROM subscriptions").fetchone()[0] == 1
