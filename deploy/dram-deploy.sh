#!/usr/bin/env bash
# Installed on the server as /usr/local/sbin/dram-deploy. Reads a .tar.gz of the code on standard input,
# installs it, and puts the previous code back if the website doesn't come up.
# Settings (.env), uploads, customer files and logs are never touched.
set -euo pipefail

APP=/srv/dram
BACKUPS=/var/backups/dram
KEEP=(--exclude=/.env --exclude=/venv --exclude=/uploads --exclude=/private_uploads --exclude=/logs
      --exclude=/rds-ca.pem --exclude=__pycache__)

exec 9>/run/lock/dram-deploy.lock
flock -n 9 || { echo "Another deployment is already running."; exit 1; }

as_app() { sudo -u dram -H "$@"; }
healthy() {
  for _ in $(seq 1 15); do
    sleep 2
    [ "$(curl -s -o /dev/null -m 10 -w '%{http_code}' -H 'Host: dramartstation.com' \
          -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/)" = "200" ] && return 0
  done
  return 1
}

work=$(mktemp -d /tmp/dram-deploy.XXXXXX)
trap 'rm -rf "$work"' EXIT
head -c 50000000 >"$work/code.tar.gz"
mkdir "$work/new"
chown -R dram:dram "$work"
as_app tar -xzf "$work/code.tar.gz" -C "$work/new"
for f in wsgi.py config.py requirements.txt app/__init__.py migrations/env.py; do
  [ -f "$work/new/$f" ] || { echo "This is not a D.Ram code archive ($f is missing)."; exit 1; }
done

mkdir -p "$BACKUPS"
chmod 700 "$BACKUPS"
previous="$BACKUPS/code-$(date +%Y%m%d-%H%M%S).tar.gz"
tar -czf "$previous" -C "$APP" --exclude=./.env --exclude=./venv --exclude=./uploads \
    --exclude=./private_uploads --exclude=./logs --exclude='*__pycache__*' .
ls -1t "$BACKUPS"/code-*.tar.gz | tail -n +6 | xargs -r rm -f   # keep the last five

restore() {
  echo "Putting the previous code back..."
  mkdir "$work/old"
  tar -xzf "$previous" -C "$work/old"
  chown -R dram:dram "$work/old"
  as_app rsync -a --delete "${KEEP[@]}" "$work/old/" "$APP/"
  as_app "$APP/venv/bin/pip" install --quiet --no-cache-dir -r "$APP/requirements.txt"
  systemctl restart dram
  healthy && echo "Previous version is running again." || echo "The previous version is NOT responding either."
}

echo "Installing new code..."
if ! { as_app rsync -a --delete "${KEEP[@]}" "$work/new/" "$APP/" &&
       as_app "$APP/venv/bin/pip" install --quiet --no-cache-dir -r "$APP/requirements.txt" &&
       (cd "$APP" && as_app venv/bin/python -m flask --app wsgi.py db upgrade) &&
       systemctl restart dram && healthy; }; then
  journalctl -u dram -n 20 --no-pager | grep -E "Error|error" | tail -5 || true
  restore
  echo "DEPLOYMENT FAILED. (Any database changes that already ran are not reversed.)"
  exit 1
fi
echo "DEPLOYED: the website is running the new code."
