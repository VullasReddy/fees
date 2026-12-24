"""Backup: all data as JSON (works for SQLite and PostgreSQL) plus the private KYC files, in one zip. Keeps the newest BACKUP_KEEP."""
import io
import zipfile

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Make a backup zip of the data and the uploaded documents in the backups folder."

    def handle(self, *a, **k):
        d = settings.BACKUP_DIR
        d.mkdir(parents=True, exist_ok=True)
        out = d / f"feenest-{timezone.localtime():%Y%m%d-%H%M%S}.zip"
        data = io.StringIO()
        call_command("dumpdata", "--natural-foreign", "--natural-primary", "-e", "contenttypes", "-e", "auth.permission",
                     "-e", "sessions", "-e", "core.queuedemail", stdout=data)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("data.json", data.getvalue())
            root = settings.PRIVATE_ROOT
            if root.exists():
                for f in root.rglob("*"):
                    if f.is_file():
                        z.write(f, "private_uploads/" + f.relative_to(root).as_posix())
            z.writestr("HOW_TO_RESTORE.txt", "1. Make an empty database and run: python manage.py migrate\\n"
                       "2. python manage.py loaddata data.json   (unzip first)\\n3. Copy private_uploads back into the FeeNest folder.\\n")
        old = sorted(d.glob("feenest-*.zip"))[:-settings.BACKUP_KEEP]
        for f in old:
            f.unlink()
        self.stdout.write(f"Backup made: {out.name} ({out.stat().st_size // 1024} KB). Kept {min(len(list(d.glob('feenest-*.zip'))), settings.BACKUP_KEEP)}.")
