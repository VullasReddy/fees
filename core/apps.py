from django.apps import AppConfig
from django.db.models.signals import post_migrate


def lock_supabase_api(using="default", **kwargs):
    """Supabase also serves every table in the public schema through its web API (anon / authenticated keys).
    FeeNest never uses that API, so after each migrate: turn on row level security with no rules
    (the API sees nothing) and take away those roles' rights. Django logs in as the table owner, so it is not affected."""
    from django.conf import settings
    from django.db import connections
    conn = connections[using]
    if conn.vendor != "postgresql" or not getattr(settings, "LOCK_SUPABASE_API", True):
        return
    with conn.cursor() as cur:
        cur.execute("""select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                       where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity and pg_get_userbyid(c.relowner) = current_user""")
        for (name,) in cur.fetchall():
            cur.execute(f'alter table public."{name}" enable row level security')
        cur.execute("select rolname from pg_roles where rolname in ('anon', 'authenticated')")
        for (role,) in cur.fetchall():
            cur.execute(f'revoke all on all tables in schema public from "{role}"')
            cur.execute(f'revoke all on all sequences in schema public from "{role}"')


class CoreConfig(AppConfig):
    name = "core"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        post_migrate.connect(lock_supabase_api, sender=self, dispatch_uid="lock_supabase_api")
