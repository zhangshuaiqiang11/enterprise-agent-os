from packages.services.sandbox_admin import decide_access


def test_rbac_denies_without_permission():
    allowed, reason = decide_access(
        permissions=("file:read",),
        user_id="u1",
        tenant_id="t1",
        instance_tenant="t1",
        instance_owner="u1",
        grants=set(),
        action="read",
    )
    assert allowed is False
    assert reason == "RBAC_DENIED"


def test_cross_tenant_is_denied_even_for_admin():
    allowed, reason = decide_access(
        permissions=("sandbox:read", "sandbox:admin"),
        user_id="u1",
        tenant_id="t1",
        instance_tenant="t2",
        instance_owner="u2",
        grants=set(),
        action="read",
    )
    assert allowed is False
    assert reason == "TENANT_DENIED"


def test_owner_with_rbac_can_read():
    allowed, reason = decide_access(
        permissions=("sandbox:read",),
        user_id="u1",
        tenant_id="t1",
        instance_tenant="t1",
        instance_owner="u1",
        grants=set(),
        action="read",
    )
    assert allowed is True
    assert reason == "OWNER"


def test_same_tenant_without_grant_is_hidden():
    allowed, reason = decide_access(
        permissions=("sandbox:read",),
        user_id="u1",
        tenant_id="t1",
        instance_tenant="t1",
        instance_owner="u2",
        grants=set(),
        action="read",
    )
    assert allowed is False
    assert reason == "ACL_DENIED"


def test_acl_grant_allows_inspect():
    allowed, reason = decide_access(
        permissions=("sandbox:inspect",),
        user_id="u1",
        tenant_id="t1",
        instance_tenant="t1",
        instance_owner="u2",
        grants={"sandbox:inspect"},
        action="inspect",
    )
    assert allowed is True
    assert reason == "ACL"


def test_admin_can_read_tenant_instance():
    allowed, reason = decide_access(
        permissions=("sandbox:read", "sandbox:admin"),
        user_id="admin",
        tenant_id="t1",
        instance_tenant="t1",
        instance_owner="u2",
        grants=set(),
        action="read",
    )
    assert allowed is True
    assert reason == "ADMIN"
