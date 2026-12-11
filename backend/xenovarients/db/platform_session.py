"""The platform admin's cross-tenant read session.

**Why this is a separate engine.** The tenant tables carry Row Level Security
policies keyed on ``app.business_id``. The application role is created with
``NOBYPASSRLS`` so that a bug in the tenant session cannot leak one tenant's
rows to another. The platform admin portal, by contrast, *must* read across
every tenant — a support engineer looking at one tenant's delivery failures is
still reading one tenant, but the dashboard reads all of them at once.

So the portal gets its own connection, as a role that can bypass RLS, and its
own session factory that does **not** install the ORM tenant filter. The two
are separated on purpose:

- A tenant request can never reach this session. The admin routers use it
  only, and the admin routers are guarded by the platform token's audience.
- A query in this session cannot accidentally become tenant-scoped, because
  the ORM filter that would add ``business_id = ...`` is not installed.

**Reads only.** Nothing here writes to a tenant table. The portal's writes go
through the ordinary tenant-scoped sessions and the tenant's own application
paths, so RLS still protects writes.

If ``platform_database_url`` is not configured, this falls back to the
application URL. In development that is the same database and the portal works.
In production it means the portal runs on the RLS-restricted role and the
cross-tenant views come back empty — so the setting is required there, and
``platform_reads_available`` reports whether the bypass is actually in place.
"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from xenovarients.core.config import get_settings

_settings = get_settings()

#: Whether the platform session can actually read across tenants. False when the
#: portal is running on the same RLS-restricted role as the tenant application.
_platform_reads_available = bool(_settings.platform_database_url)

if _platform_reads_available:
    platform_engine = create_async_engine(
        str(_settings.platform_database_url),
        echo=_settings.db_echo,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )
else:
    platform_engine = create_async_engine(
        str(_settings.database_url),
        echo=_settings.db_echo,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )

PlatformSessionLocal = async_sessionmaker(
    platform_engine, class_=AsyncSession, expire_on_commit=False
)


def platform_reads_available() -> bool:
    """Whether the cross-tenant reads are backed by an RLS-bypassing role.

    The log views report this rather than returning empty lists, so a
    misconfigured deployment is visible instead of looking like a quiet day.
    """
    return _platform_reads_available


async def platform_session() -> AsyncIterator[AsyncSession]:
    """A session with no tenant bound and no ORM tenant filter.

    Use this only from the admin routers, and only for reads of *tenant*
    tables. The role behind it has SELECT only on those, so a write here
    fails loudly rather than quietly half-working.

    Writes to platform tables — the audit trail, the unmask request log — go
    through :func:`admin_session` instead, which uses the application role.
    """
    async with PlatformSessionLocal() as session:
        yield session


async def dispose_platform_engine() -> None:
    await platform_engine.dispose()


__all__ = [
    "PlatformSessionLocal",
    "platform_engine",
    "platform_reads_available",
    "platform_session",
]
