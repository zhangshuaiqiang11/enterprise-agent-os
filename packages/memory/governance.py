import json

from datetime import datetime, timedelta, timezone

from packages.memory.runtime import (
    MemoryDenied,
    decode_json,
)


class MemoryGovernance:

    def __init__(self, runtime):
        self.runtime = runtime

    async def _audit(
        self,
        conn,
        identity,
        operation,
        scope,
        key,
        reason,
        version=None,
    ):

        await self.runtime.audit(
            conn,
            identity,
            operation,
            scope,
            key,
            True,
            reason,
            version,
        )

    async def _snapshot(
        self,
        conn,
        identity,
        row,
        reason,
    ):

        snapshot = {
            "value": decode_json(row["value"]),
            "version": row["version"],
            "status": row["status"],
            "source_agent_id": row["source_agent_id"],
            "source_type": row["source_type"],
            "source_ref": row["source_ref"],
            "evidence": decode_json(row["evidence"]),
            "confidence": float(row["confidence"]),
            "authority_rank": row["authority_rank"],
            "priority": row["priority"],
            "sensitivity": row["sensitivity"],
            "expires_at": (
                row["expires_at"].isoformat() if row["expires_at"] else None
            ),
        }

        await conn.execute(
            """
            INSERT INTO agent_memory_history (
                memory_id,
                tenant_id,
                version,
                snapshot,
                change_reason,
                changed_by,
                trace_id
            )
            VALUES (
                $1,$2,$3,$4::jsonb,$5,$6,$7
            )
            ON CONFLICT (memory_id, version)
            DO NOTHING
            """,
            row["id"],
            identity.tenant_id,
            row["version"],
            json.dumps(snapshot, ensure_ascii=False),
            reason,
            identity.agent_id,
            identity.trace_id,
        )

    async def _enqueue(
        self,
        conn,
        tenant_id,
        memory_id,
        version,
    ):

        await conn.execute(
            """
            INSERT INTO agent_memory_outbox (
                tenant_id,
                memory_id,
                version,
                event_type
            )
            VALUES ($1,$2,$3,'memory.upsert')
            ON CONFLICT DO NOTHING
            """,
            tenant_id,
            memory_id,
            version,
        )

    async def _insert_active(
        self,
        conn,
        identity,
        candidate,
    ):

        row = await conn.fetchrow(
            """
            INSERT INTO agent_memory_records (
                tenant_id,
                scope,
                owner_agent_id,
                namespace,
                memory_key,
                value,
                priority,
                sensitivity,
                source_agent_id,
                source_task_id,
                source_trace_id,
                expires_at,
                source_type,
                source_ref,
                evidence,
                confidence,
                authority_rank,
                last_verified_at
            )
            VALUES (
                $1,$2,$3,$4,$5,$6::jsonb,
                $7,$8,$9,$10,$11,$12,
                $13,$14,$15::jsonb,$16,$17,NOW()
            )
            RETURNING id, version
            """,
            identity.tenant_id,
            candidate["scope"],
            candidate["owner_agent_id"],
            candidate["namespace"],
            candidate["memory_key"],
            json.dumps(
                decode_json(candidate["value"]),
                ensure_ascii=False,
            ),
            candidate["priority"],
            candidate["sensitivity"],
            candidate["source_agent_id"],
            candidate["source_task_id"],
            candidate["source_trace_id"],
            candidate["expires_at"],
            candidate["source_type"],
            candidate["source_ref"],
            json.dumps(
                decode_json(candidate["evidence"]),
                ensure_ascii=False,
            ),
            candidate["confidence"],
            candidate["authority_rank"],
        )

        await conn.execute(
            """
            UPDATE agent_memory_candidates
            SET status = 'approved'
            WHERE candidate_id = $1
            """,
            candidate["candidate_id"],
        )

        await self._enqueue(
            conn,
            identity.tenant_id,
            row["id"],
            row["version"],
        )

        return row

    async def _promote_candidate(
        self,
        conn,
        identity,
        current,
        candidate,
        reason,
    ):

        await self._snapshot(
            conn,
            identity,
            current,
            reason,
        )

        row = await conn.fetchrow(
            """
            UPDATE agent_memory_records
            SET
                value = $1::jsonb,
                priority = $2,
                sensitivity = $3,
                version = version + 1,
                source_agent_id = $4,
                source_task_id = $5,
                source_trace_id = $6,
                expires_at = $7,
                source_type = $8,
                source_ref = $9,
                evidence = $10::jsonb,
                confidence = $11,
                authority_rank = $12,
                last_verified_at = NOW(),
                updated_at = NOW(),
                status = 'active'
            WHERE id = $13
            RETURNING id, version
            """,
            json.dumps(
                decode_json(candidate["value"]),
                ensure_ascii=False,
            ),
            candidate["priority"],
            candidate["sensitivity"],
            candidate["source_agent_id"],
            candidate["source_task_id"],
            candidate["source_trace_id"],
            candidate["expires_at"],
            candidate["source_type"],
            candidate["source_ref"],
            json.dumps(
                decode_json(candidate["evidence"]),
                ensure_ascii=False,
            ),
            candidate["confidence"],
            candidate["authority_rank"],
            current["id"],
        )

        await conn.execute(
            """
            UPDATE agent_memory_candidates
            SET status = 'approved'
            WHERE candidate_id = $1
            """,
            candidate["candidate_id"],
        )

        await self._enqueue(
            conn,
            identity.tenant_id,
            row["id"],
            row["version"],
        )

        return row

    async def submit_candidate(
        self,
        identity,
        scope,
        namespace,
        key,
        value,
        source_type,
        evidence,
        confidence,
        source_ref=None,
        priority=50,
        sensitivity="internal",
        ttl_seconds=None,
    ):

        if scope == "private":

            if "memory:private:write" not in identity.permissions:
                raise MemoryDenied("PRIVATE_WRITE_DENIED")

            owner = identity.agent_id

        elif scope == "shared":

            if "memory:shared:write" not in identity.permissions:
                raise MemoryDenied("SHARED_WRITE_DENIED")

            owner = None

        else:

            raise ValueError("Invalid memory scope")

        if (sensitivity in ("confidential", "restricted")
                and "memory:sensitive:write" not in identity.permissions):
            raise MemoryDenied("SENSITIVE_MEMORY_DENIED")

        if not 0 <= confidence <= 1:
            raise ValueError("confidence must be 0..1")

        if not 0 <= priority <= 100:
            raise ValueError("priority must be 0..100")

        evidence = evidence or []

        expires_at = None

        if ttl_seconds is not None:

            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)

        value_json = json.dumps(
            value,
            ensure_ascii=False,
        )

        evidence_json = json.dumps(
            evidence,
            ensure_ascii=False,
        )

        lock_material = "|".join(
            [
                identity.tenant_id,
                scope,
                owner or "",
                namespace,
                key,
            ]
        )

        async with self.runtime.pool.acquire() as conn:

            async with conn.transaction():

                await conn.fetchval(
                    """
                    SELECT pg_advisory_xact_lock(
                        hashtextextended($1, 0)
                    )
                    """,
                    lock_material,
                )

                policy = await conn.fetchrow(
                    """
                    SELECT *
                    FROM agent_memory_authority_policies
                    WHERE tenant_id = $1
                      AND namespace = $2
                      AND allowed_agent_id = $3
                      AND source_type = $4
                      AND enabled = TRUE
                    """,
                    identity.tenant_id,
                    namespace,
                    identity.agent_id,
                    source_type,
                )

                if policy is None:

                    raise MemoryDenied("NO_AUTHORITY_POLICY")

                current = await conn.fetchrow(
                    """
                    SELECT *
                    FROM agent_memory_records
                    WHERE tenant_id = $1
                      AND scope = $2
                      AND owner_agent_id
                          IS NOT DISTINCT FROM $3
                      AND namespace = $4
                      AND memory_key = $5
                    FOR UPDATE
                    """,
                    identity.tenant_id,
                    scope,
                    owner,
                    namespace,
                    key,
                )

                if (current is not None and current["sensitivity"] in ("confidential", "restricted")
                        and "memory:sensitive:write" not in identity.permissions):
                    raise MemoryDenied("SENSITIVE_MEMORY_DENIED")

                candidate = await conn.fetchrow(
                    """
                    INSERT INTO agent_memory_candidates (
                        tenant_id,
                        scope,
                        owner_agent_id,
                        namespace,
                        memory_key,
                        value,
                        source_agent_id,
                        source_type,
                        source_ref,
                        evidence,
                        confidence,
                        authority_rank,
                        priority,
                        sensitivity,
                        expires_at,
                        source_trace_id,
                        source_task_id
                    )
                    VALUES (
                        $1,$2,$3,$4,$5,$6::jsonb,
                        $7,$8,$9,$10::jsonb,$11,$12,
                        $13,$14,$15,$16,$17
                    )
                    RETURNING *
                    """,
                    identity.tenant_id,
                    scope,
                    owner,
                    namespace,
                    key,
                    value_json,
                    identity.agent_id,
                    source_type,
                    source_ref,
                    evidence_json,
                    confidence,
                    policy["authority_rank"],
                    priority,
                    sensitivity,
                    expires_at,
                    identity.trace_id,
                    identity.task_id,
                )

                eligible = (
                    not policy["requires_evidence"] or bool(evidence)
                ) and confidence >= float(policy["min_confidence"])

                # 第一种：此前没有任何正式记忆

                if current is None:

                    if policy["auto_approve"] and eligible:

                        row = await self._insert_active(
                            conn,
                            identity,
                            candidate,
                        )

                        await self._audit(
                            conn,
                            identity,
                            "write",
                            scope,
                            key,
                            "INITIAL_AUTO_APPROVED",
                            row["version"],
                        )

                        return {
                            "status": "active",
                            "candidate_id": str(candidate["candidate_id"]),
                            "memory_id": str(row["id"]),
                            "version": row["version"],
                        }

                    await self._audit(
                        conn,
                        identity,
                        "candidate",
                        scope,
                        key,
                        "PENDING_REVIEW",
                    )

                    return {
                        "status": "pending_review",
                        "candidate_id": str(candidate["candidate_id"]),
                    }

                # 第二种：当前记忆已被过期或撤销

                if (current["status"] == "deleted" or
                        (current["expires_at"] and current["expires_at"] <= datetime.now(timezone.utc))):

                    if policy["auto_approve"] and eligible:

                        row = await self._promote_candidate(
                            conn,
                            identity,
                            current,
                            candidate,
                            "MEMORY_REACTIVATED",
                        )

                        await self._audit(
                            conn,
                            identity,
                            "write",
                            scope,
                            key,
                            "REACTIVATED",
                            row["version"],
                        )

                        return {
                            "status": "active",
                            "memory_id": str(row["id"]),
                            "version": row["version"],
                        }

                    return {
                        "status": "pending_review",
                        "candidate_id": str(candidate["candidate_id"]),
                    }

                # 第三种：新旧事实完全相同

                if decode_json(current["value"]) == value:

                    await conn.execute(
                        """
                        UPDATE agent_memory_records
                        SET last_verified_at = NOW()
                        WHERE id = $1
                        """,
                        current["id"],
                    )

                    await conn.execute(
                        """
                        UPDATE agent_memory_candidates
                        SET status = 'corroborated'
                        WHERE candidate_id = $1
                        """,
                        candidate["candidate_id"],
                    )

                    await self._audit(
                        conn,
                        identity,
                        "verify",
                        scope,
                        key,
                        "SAME_FACT_CORROBORATED",
                        current["version"],
                    )

                    return {
                        "status": "corroborated",
                        "memory_id": str(current["id"]),
                        "version": current["version"],
                    }

                # 第四种：高权威来源自动升级

                can_auto_promote = (
                    eligible
                    and policy["auto_approve"]
                    and policy["auto_promote_higher"]
                    and policy["authority_rank"] > current["authority_rank"]
                )

                if can_auto_promote:

                    row = await self._promote_candidate(
                        conn,
                        identity,
                        current,
                        candidate,
                        "HIGHER_AUTHORITY_SOURCE",
                    )

                    await conn.execute(
                        """
                        INSERT INTO agent_memory_conflicts (
                            tenant_id,
                            current_memory_id,
                            candidate_id,
                            status,
                            resolution_strategy,
                            winner_memory_id,
                            resolution_reason,
                            trace_id,
                            resolved_at
                        )
                        VALUES (
                            $1,$2,$3,'resolved',
                            'authority_precedence',
                            $2,$4,$5,NOW()
                        )
                        """,
                        identity.tenant_id,
                        current["id"],
                        candidate["candidate_id"],
                        "Verified higher-authority source",
                        identity.trace_id,
                    )

                    await self._audit(
                        conn,
                        identity,
                        "resolve",
                        scope,
                        key,
                        "AUTO_AUTHORITY_PRECEDENCE",
                        row["version"],
                    )

                    return {
                        "status": "auto_promoted",
                        "memory_id": str(row["id"]),
                        "version": row["version"],
                    }

                # 第五种：无法自动裁决，创建冲突任务

                conflict = await conn.fetchrow(
                    """
                    INSERT INTO agent_memory_conflicts (
                        tenant_id,
                        current_memory_id,
                        candidate_id,
                        status,
                        trace_id
                    )
                    VALUES ($1,$2,$3,'open',$4)
                    RETURNING conflict_id
                    """,
                    identity.tenant_id,
                    current["id"],
                    candidate["candidate_id"],
                    identity.trace_id,
                )

                await self._audit(
                    conn,
                    identity,
                    "conflict",
                    scope,
                    key,
                    "HUMAN_REVIEW_REQUIRED",
                    current["version"],
                )

                return {
                    "status": "conflict_open",
                    "conflict_id": str(conflict["conflict_id"]),
                    "candidate_id": str(candidate["candidate_id"]),
                    "current_version": current["version"],
                }

    async def resolve_conflict(
        self,
        identity,
        conflict_id,
        decision,
        reason,
    ):

        if "memory:conflict:resolve" not in identity.permissions:

            raise MemoryDenied("CONFLICT_RESOLUTION_DENIED")

        if decision not in (
            "accept_candidate",
            "keep_current",
        ):

            raise ValueError("Invalid decision")

        if not reason or not reason.strip():
            raise ValueError("Resolution reason is required")

        async with self.runtime.pool.acquire() as conn:

            async with conn.transaction():

                conflict = await conn.fetchrow(
                    """
                    SELECT *
                    FROM agent_memory_conflicts
                    WHERE conflict_id = $1
                      AND tenant_id = $2
                    FOR UPDATE
                    """,
                    conflict_id,
                    identity.tenant_id,
                )

                if conflict is None:
                    raise KeyError("Conflict not found")

                if conflict["status"] != "open":
                    raise ValueError("Conflict already resolved")

                candidate = await conn.fetchrow(
                    """
                    SELECT *
                    FROM agent_memory_candidates
                    WHERE candidate_id = $1
                      AND tenant_id = $2
                    FOR UPDATE
                    """,
                    conflict["candidate_id"],
                    identity.tenant_id,
                )

                current = await conn.fetchrow(
                    """
                    SELECT *
                    FROM agent_memory_records
                    WHERE id = $1
                      AND tenant_id = $2
                    FOR UPDATE
                    """,
                    conflict["current_memory_id"],
                    identity.tenant_id,
                )

                if current is None or candidate is None:
                    raise KeyError("Memory conflict records unavailable")
                if (any(row["sensitivity"] in ("confidential", "restricted") for row in (current, candidate))
                        and "memory:sensitive:write" not in identity.permissions):
                    raise MemoryDenied("SENSITIVE_MEMORY_DENIED")

                if decision == "accept_candidate":

                    row = await self._promote_candidate(
                        conn,
                        identity,
                        current,
                        candidate,
                        "HUMAN_APPROVED_CONFLICT",
                    )

                    strategy = "human_accept_candidate"

                    winner_id = row["id"]

                else:

                    await conn.execute(
                        """
                        UPDATE agent_memory_candidates
                        SET status = 'rejected'
                        WHERE candidate_id = $1
                        """,
                        candidate["candidate_id"],
                    )

                    strategy = "human_keep_current"

                    winner_id = current["id"]

                await conn.execute(
                    """
                    UPDATE agent_memory_conflicts
                    SET
                        status = 'resolved',
                        resolution_strategy = $1,
                        winner_memory_id = $2,
                        resolved_by = $3,
                        resolution_reason = $4,
                        resolved_at = NOW()
                    WHERE conflict_id = $5
                    """,
                    strategy,
                    winner_id,
                    identity.user_id,
                    reason,
                    conflict_id,
                )

                await self._audit(
                    conn,
                    identity,
                    "resolve",
                    current["scope"],
                    current["memory_key"],
                    strategy.upper(),
                    (
                        current["version"] + 1
                        if decision == "accept_candidate"
                        else current["version"]
                    ),
                )

                return {
                    "status": "resolved",
                    "strategy": strategy,
                    "memory_id": str(winner_id),
                }

    async def expire_due(self, identity):

        if "memory:admin:expire" not in identity.permissions:

            raise MemoryDenied("MEMORY_EXPIRATION_DENIED")

        expired_count = 0

        async with self.runtime.pool.acquire() as conn:

            async with conn.transaction():

                rows = await conn.fetch(
                    """
                    SELECT *
                    FROM agent_memory_records
                    WHERE tenant_id = $1
                      AND status = 'active'
                      AND expires_at IS NOT NULL
                      AND expires_at <= NOW()
                    FOR UPDATE SKIP LOCKED
                    """,
                    identity.tenant_id,
                )

                for row in rows:

                    await self._snapshot(
                        conn,
                        identity,
                        row,
                        "TTL_EXPIRED",
                    )

                    updated = await conn.fetchrow(
                        """
                        UPDATE agent_memory_records
                        SET
                            status = 'deleted',
                            version = version + 1,
                            updated_at = NOW()
                        WHERE id = $1
                        RETURNING version
                        """,
                        row["id"],
                    )

                    await conn.execute(
                        """
                        INSERT INTO agent_memory_outbox (
                            tenant_id,
                            memory_id,
                            version,
                            event_type
                        )
                        VALUES (
                            $1,$2,$3,'memory.expire'
                        )
                        ON CONFLICT DO NOTHING
                        """,
                        identity.tenant_id,
                        row["id"],
                        updated["version"],
                    )

                    await self._audit(
                        conn,
                        identity,
                        "expire",
                        row["scope"],
                        row["memory_key"],
                        "TTL_EXPIRED",
                        updated["version"],
                    )

                    expired_count += 1

        return expired_count
