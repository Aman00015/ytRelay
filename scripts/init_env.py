"""Create the root .env without replacing an existing workspace configuration."""
from pathlib import Path
from secrets import token_urlsafe

root = Path(__file__).resolve().parents[1]
example = (root / ".env.example").read_text(encoding="utf-8")
output = (example.replace("ADMIN_TOKEN=\n", f"ADMIN_TOKEN={token_urlsafe(32)}\n")
          .replace("ENCRYPTION_KEY=\n", f"ENCRYPTION_KEY={token_urlsafe(32)}=\n"))
try:
    with (root / ".env").open("x", encoding="utf-8") as config:
        config.write(output)
except FileExistsError:
    raise SystemExit(".env already exists. Keep its encryption key to preserve saved credentials.")
print("Created .env. Use its ADMIN_TOKEN to unlock the workspace.")
