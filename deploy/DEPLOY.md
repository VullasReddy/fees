# Putting FeeNest live on a VPS (Ubuntu 24.04)

1. Point your domain's A record to the VPS IP.
2. On the VPS:
   ```
   sudo apt update && sudo apt install -y python3-venv nginx certbot python3-certbot-nginx postgresql-client
   sudo timedatectl set-timezone Asia/Kolkata
   sudo adduser --disabled-password feenest && sudo -iu feenest
   git clone <your private repo> feenest && cd feenest
   python3 -m venv venv && venv/bin/pip install -r requirements.txt
   cp .env.example .env && nano .env
   ```
   In `.env` set: `DEBUG=False`, a new long `SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL`,
   `DATABASE_URL` (Supabase), the `EMAIL_*` lines, and your `FEENEST_*` details. The site will not start with DEBUG=False and no email.
3. ```
   venv/bin/python manage.py migrate
   venv/bin/python manage.py collectstatic --noinput
   venv/bin/python manage.py createsuperuser      # your owner login; then set role to super (see below)
   mkdir -p ~/backups
   ```
   Owner role: `venv/bin/python manage.py shell -c "from core.models import User; User.objects.filter(is_superuser=True).update(role='super')"`
4. As root: copy `deploy/feenest.service` and `deploy/feenest-mail.service` to `/etc/systemd/system/`, then
   `systemctl enable --now feenest feenest-mail`. In .env set `EMAIL_QUEUE=True` and `OWNER_EMAIL=` (server errors are emailed there).
   Copy `deploy/nginx-feenest.conf` to `/etc/nginx/sites-available/feenest`, link it into `sites-enabled`, `nginx -t && systemctl reload nginx`.
5. `certbot --nginx -d feenest.in -d www.feenest.in` (free https).
6. As the feenest user, `crontab -e` and paste `deploy/crontab.txt`.
7. Log in as the owner. FeeNest asks you to turn on **2-step login** (authenticator app) before anything else. Save the backup codes.
8. Do not run `manage.py seed` on the live server. Never put `.env` or `private_uploads` on GitHub.

Restore a backup: unzip it, then `venv/bin/python manage.py migrate && venv/bin/python manage.py loaddata data.json`, and copy `private_uploads` back.

Update later: `git pull && venv/bin/pip install -r requirements.txt && venv/bin/python manage.py migrate && venv/bin/python manage.py collectstatic --noinput && sudo systemctl restart feenest feenest-mail`
