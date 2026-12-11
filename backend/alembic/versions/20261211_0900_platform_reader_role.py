"""platform reader role

Revision ID: 20261211_platform_reader_role
Revises: 20261210_platform_admin_portal

Creates ``xenovarients_platform`` — the role the admin portal's cross-tenant
reads connect as.

**Why a second role at all.** Every tenant-scoped table carries a Row Level
Security policy keyed on ``app.business_id``, and the application role is
created ``NOBYPASSRLS`` on purpose: a bug in the tenant session must not be
able to leak one tenant's rows to another.

The admin portal is the opposite case. It is cross-tenant by definition — the
dashboard, the log views and the usage report all read every tenant at once —
so its reads need a role that is exempt from those policies.

The separation that makes this safe:

- The application role keeps ``NOBYPASSRLS``. Nothing the tenant application
  does can widen its own access.
- The platform role is granted ``SELECT`` only. It cannot write to a tenant
  table, so even a compromised portal route cannot mutate tenant data
  through it.
- The platform role is not used for tenant requests. The tenant dependency
  chain never touches this engine, and the portal's own routes are guarded by
  the platform token audience, so a tenant token cannot reach it (AD-T09).

The portal role needs the password to be set out of band. The default below
matches the application role's development password so a local setup works
without extra steps; a deployment must override it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261211_platform_reader_role"
down_revision: str | None = "20261210_platform_admin_portal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PLATFORM_ROLE = "xenovarients_platform"
PLATFORM_PASSWORD = "xenovarients_app"


def upgrade() -> None:
    op.execute(
        f"DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{PLATFORM_ROLE}') THEN "
        f"CREATE ROLE {PLATFORM_ROLE} LOGIN PASSWORD '{PLATFORM_PASSWORD}' "
        f"NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE; "
        f"END IF; "
        f"END $$;"
    )
    # SELECT only. The portal reads across tenants; it never writes to them.
    op.execute(f"GRANT USAGE ON SCHEMA public TO {PLATFORM_ROLE}")
    op.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {PLATFORM_ROLE}")
    # Default privileges cover tables created by later migrations.
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT ON TABLES TO {PLATFORM_ROLE}"
    )


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {PLATFORM_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {PLATFORM_ROLE}")
    # The role itself is left in place: dropping it needs CREATEROLE + ADMIN
    # options the migration owner does not normally hold, and a failed
    # downgrade would abort the chain.
