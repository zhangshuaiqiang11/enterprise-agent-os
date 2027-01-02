from packages.sandbox.isolation import (
    ISOLATION_SCOPE,
    metadata_belongs_to_tenant,
    run_metadata,
    scope_token,
)


def test_run_metadata_marks_one_run_one_sandbox():
    meta = run_metadata(
        component="coding-preview",
        run_id="a" * 32,
        tenant_id="shenzhen",
        owner_id="user-002",
    )
    assert meta["isolation"] == ISOLATION_SCOPE
    assert meta["run_id"] == "a" * 32
    assert meta["tenant_scope"] == scope_token("shenzhen")
    assert meta["owner_scope"] == scope_token("user-002")
    assert "conversation_id" not in meta


def test_tenant_hash_does_not_match_other_tenant():
    meta = run_metadata(
        component="audit",
        run_id="b" * 32,
        tenant_id="shenzhen",
        owner_id="user-002",
    )
    assert metadata_belongs_to_tenant(meta, "shenzhen") is True
    assert metadata_belongs_to_tenant(meta, "shanghai") is False


def test_plain_tenant_id_still_matches_legacy_debug_labels():
    assert metadata_belongs_to_tenant({"tenant_id": "shenzhen"}, "shenzhen") is True
    assert metadata_belongs_to_tenant({"tenant_id": "shenzhen"}, "shanghai") is False
