"""Same principal as Studio. Only a scoped read of the current owner's run."""
import logging
from functools import lru_cache
from fastapi import APIRouter, Depends, HTTPException, Response
from packages.evaluation.d06.engine import pair
from packages.evaluation.d06.store import snapshot
from starlette.concurrency import run_in_threadpool

log=logging.getLogger(__name__)


async def scoped_doc(tenant, owner, run_id):
    from sqlalchemy import select
    from packages.database.models import StudioRun
    from packages.database.session import SessionLocal
    async with SessionLocal() as db:
        return await db.scalar(select(StudioRun.doc).where(
            StudioRun.id==run_id, StudioRun.tenant==tenant, StudioRun.owner==owner))


@lru_cache(maxsize=1)
def samples():
    return pair()


def build_router(viewer, lookup=scoped_doc):
    router = APIRouter(prefix="/api/v1/day06/evidence", tags=["Day06"])
    def permit(user, response):
        if not user.tenant_id or not user.user_id or "agent:invoke" not in user.permissions:
            raise HTTPException(403,"forbidden")
        response.headers["Cache-Control"]="private, no-store"

    @router.get("/reference")
    def reference(response: Response, user=Depends(viewer)):
        permit(user,response)
        return samples()

    @router.get("/runs/{run_id}")
    async def run(run_id:str,response:Response,user=Depends(viewer)):
        permit(user,response)
        if len(run_id)>128:
            raise HTTPException(404)
        doc=await lookup(user.tenant_id,user.user_id,run_id)
        if not isinstance(doc, dict) or doc.get("deleted"):
            raise HTTPException(404)
        log.info("day06.evidence.read tenant=%s actor=%s",user.tenant_id,user.user_id)
        return await run_in_threadpool(snapshot,user.tenant_id,user.user_id,run_id,doc)
    return router
