"""Submit the representative Atom event to an isolated local WebSub callback."""
import argparse
import hashlib
import hmac
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--callback", default=os.getenv("WEBHOOK_FIXTURE_URL"),
                    help="Local URL of a verified test subscription")
args = parser.parse_args()
url = urlsplit(args.callback or "")
if (url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or not url.path.startswith("/webhooks/youtube/") or url.username or url.query or url.fragment):
    parser.error("Provide a loopback HTTP callback through --callback or WEBHOOK_FIXTURE_URL.")

fixture = Path(__file__).resolve().parents[1] / "backend/tests/fixtures/youtube_atom.xml"
timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").encode()
payload = fixture.read_bytes().replace(b"2026-01-10T19:00:00Z", timestamp).replace(b"2026-01-10T19:03:00Z", timestamp)
headers = {"Content-Type": "application/atom+xml"}
secret = os.environ.get("WEBHOOK_FIXTURE_SECRET")
if secret:
    signature = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    headers["X-Hub-Signature"] = f"sha256={signature}"
try:
    with urlopen(Request(args.callback, payload, headers), timeout=8) as response:
        print(f"Local callback returned HTTP {response.status}.")
except HTTPError as exc:
    raise SystemExit(f"Local callback declined the fixture (HTTP {exc.code}).") from None
