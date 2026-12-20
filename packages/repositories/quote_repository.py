from sqlalchemy import select, exists

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import Quote, QuoteGrant


class QuoteRepository:

    def __init__(self, db: AsyncSession):

        self.db = db

    async def get_access_attributes(
        self, quote_id: str, tenant_id: str, user_id: str, action: str
    ):

        acl_exists = exists().where(
            QuoteGrant.quote_id == Quote.id,
            QuoteGrant.user_id == user_id,
            QuoteGrant.action == action,
        )

        statement = select(Quote.id, Quote.status, acl_exists.label("has_acl")).where(
            Quote.id == quote_id, Quote.tenant_id == tenant_id
        )

        result = await self.db.execute(statement)

        return result.one_or_none()

    async def read_authorized_data(
        self, quote_id: str, tenant_id: str, user_id: str, action: str
    ):

        if action == "quote:read":

            columns = [Quote.id, Quote.title, Quote.price_cents]

        elif action == "quote:cost":

            columns = [Quote.id, Quote.title, Quote.cost_cents]

        else:
            raise ValueError("Unknown action")

        acl_exists = exists().where(
            QuoteGrant.quote_id == Quote.id,
            QuoteGrant.user_id == user_id,
            QuoteGrant.action == action,
        )

        statement = select(*columns).where(
            Quote.id == quote_id,
            Quote.tenant_id == tenant_id,
            Quote.status == "published",
            acl_exists,
        )

        result = await self.db.execute(statement)

        return result.mappings().one_or_none()
