"""All knowledge access is scoped to the caller's tenant and live memberships."""
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select

from packages.database.models import Role, User, UserRole
from packages.repositories.role_permissions import effective_role_permissions
from packages.services.user_service import ACCOUNT_DISPLAY_NAMES

from .library_models import Department, Document, Event, Library, now


def can_search(permissions):
    return "agent:invoke" in permissions and "knowledge:read" in permissions


def require_read(user):
    if not can_search(user.permissions):
        raise HTTPException(403, "需要知识库检索与 Agent 调用权限")


def can_write(user):
    return can_search(user.permissions) and {"knowledge:write", "file:write", "file:read"} <= set(user.permissions)


def manager(base, user):
    return user.user_id == base.owner_id and can_write(user)


def attributes_allow(base, user, identities):
    from datetime import UTC, datetime
    if getattr(user, "knowledge_clearance", 1) < base.classification:
        return False
    if base.expires_at and base.expires_at <= datetime.now(UTC):
        return False
    return not base.allowed_departments or any(
        ("department", d) in identities for d in base.allowed_departments)


def capabilities(base, user, identities):
    owner = user.user_id == base.owner_id and base.tenant_id == user.tenant_id
    active = base.tenant_id == user.tenant_id and can_search(user.permissions) and attributes_allow(base, user, identities)
    access = scope(base, user, identities)
    whole = access.whole and not access.denied
    def delegated(action):
        if not active or not whole:
            return False
        if owner:
            return True
        matching = [r for r in base.rules if r["document_id"] is None
                    and (r["kind"], r["subject"]) in identities and action in r.get("actions", ["read"])]
        return any(r["effect"] == "allow" for r in matching) and not any(r["effect"] == "deny" for r in matching)
    publish = delegated("publish") and "knowledge:publish" in user.permissions
    write = active and owner and can_write(user)
    return dict(write=write, review=write or publish,
                manage_acl=owner and getattr(user, "knowledge_clearance", 1) >= base.classification
                and "knowledge:manage_acl" in user.permissions,
                publish=publish,
                evaluate=active and "knowledge:evaluate" in user.permissions and (owner or delegated("evaluate")))


def missing():
    return HTTPException(404, "资料不存在或未授权")


def audit(db, base, user, action, **details):
    event = Event(library_id=base.id, actor=user.user_id, action=action, details=details)
    db.add(event)
    if action != "search":
        base.updated_at = now()
    return event


async def get_base(db, user, base_id, *, write=False, action=None):
    require_read(user)
    stmt = select(Library).where(Library.tenant_id == user.tenant_id,
                                 Library.id == base_id, ~Library.removed)
    if write or action:
        stmt = stmt.with_for_update()
    base = await db.scalar(stmt.execution_options(populate_existing=True))
    if not base:
        raise missing()
    if write or action:
        caps = capabilities(base, user, await subjects(db, user))
        if not caps.get(action or "write", False):
            raise missing()
    return base


async def departments(db, tenant):
    return (await db.scalars(select(Department).where(
        Department.tenant_id == tenant
    ).order_by(Department.name).execution_options(populate_existing=True))).all()


async def subjects(db, user):
    return {("user", user.user_id), *(("role", r) for r in user.roles),
            *(("department", d.id) for d in await departments(db, user.tenant_id)
              if user.user_id in d.members)}


@dataclass
class Scope:
    whole: bool
    granted: set[str]
    denied: set[str]

    def allows(self, doc_id):
        return (self.whole or doc_id in self.granted) and doc_id not in self.denied


def scope(base, user, identities):
    if base.tenant_id != user.tenant_id or not can_search(user.permissions) or not attributes_allow(base, user, identities):
        return Scope(False, set(), set())
    if user.user_id == base.owner_id:
        return Scope(True, set(), set())
    allow, deny = set(), set()
    for rule in base.rules:
        if "read" in rule.get("actions", ["read"]) and (rule["kind"], rule["subject"]) in identities:
            (allow if rule["effect"] == "allow" else deny).add(rule["document_id"])
    if None in deny:
        return Scope(False, set(), set())
    return Scope(None in allow, allow - {None}, deny)


async def visible_docs(db, base, user, identities):
    access = scope(base, user, identities)
    caps = capabilities(base, user, identities)
    stmt = select(Document).where(Document.library_id == base.id, ~Document.removed)
    if not (caps["write"] or caps["publish"]):
        stmt = stmt.where(Document.active.is_not(None), Document.id.not_in(access.denied))
        if not access.whole:
            stmt = stmt.where(Document.id.in_(access.granted))
    docs = (await db.scalars(stmt.order_by(Document.updated_at.desc())
                            .execution_options(populate_existing=True))).all()
    if not docs and not access.whole and not caps["manage_acl"]:
        raise missing()
    return docs


async def directory(db, base, user):
    people = (await db.scalars(select(User).where(
        User.tenant_id == user.tenant_id, User.is_active
    ).order_by(User.username))).all()
    memberships = {u.id: [] for u in people}
    for uid, code in await db.execute(select(UserRole.user_id, UserRole.role_code).where(
        UserRole.user_id.in_(memberships.keys())
    )):
        memberships[uid].append(code)
    perms = await effective_role_permissions(db, user.tenant_id)
    users = []
    for u in people:
        roles = memberships[u.id]
        rights = {p for r in roles for p in perms.get(r, ())}
        users.append(dict(id=u.id, name=ACCOUNT_DISPLAY_NAMES.get(u.username, u.username),
                          roles=roles, can_search=can_search(rights), is_owner=u.id == base.owner_id,
                          clearance=u.knowledge_clearance))
    roles = [dict(id=r.code, name=r.name) for r in await db.scalars(select(Role).order_by(Role.code))]
    teams = [dict(id=d.id, name=d.name, members=d.members)
             for d in await departments(db, user.tenant_id)]
    return dict(users=users, roles=roles, departments=teams, rules=base.rules,
                revision=base.revision, can_organize="iam:manage" in user.permissions,
                attributes=dict(classification=base.classification, allowed_departments=base.allowed_departments,
                                expires_at=base.expires_at, allow_external=base.allow_external))
