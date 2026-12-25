#!/usr/bin/env bash
# Set the SMTP user for outgoing mail (in .env, 0600), send a test mail to the editors
# and restart the services. Empty user name = switch mail off.
set -e
cd "$(dirname "$0")"
umask 077
python3 - <<'PY'
import getpass, os, re, sys
from pathlib import Path
tty = open("/dev/tty", "r+b", buffering=0)
def ask(text):
    tty.write(text.encode()); return tty.readline().decode().strip()
user = ask("SMTP user name (empty = switch mail off): ")
password = getpass.getpass("SMTP password (not shown): ") if user else ""
if user and not password:
    sys.exit("No password, nothing changed.")
if re.search(r"['\\\n]", user + password):
    sys.exit("A quote or backslash is not supported, choose another password. Nothing changed.")
env = Path(".env")
lines = [l for l in env.read_text().splitlines() if not re.match(r"SMTP_(USER|PASSWORD)=", l)]
if user:
    lines += [f"SMTP_USER='{user}'", f"SMTP_PASSWORD='{password}'"]
new = Path(".env.new")
new.write_text("\n".join(lines) + "\n")
os.chmod(new, 0o600)
new.replace(env)
print("Saved in .env." if user else "Mail is off.")
PY
TOWN="${TOWN:-wageningen}"
if grep -q '^SMTP_USER=' .env; then
    TOWN="$TOWN" SCHEDULER=off .venv/bin/flask --app wsgi mail-test 2>/dev/null \
        || { echo "The test mail failed. Check the user name, password and sender domain, then run this again."; exit 1; }
fi
sudo systemctl restart --no-block lokaalnieuws lokaalnieuws-scheduler
echo "Services are restarting."
