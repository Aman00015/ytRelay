# ytRelay

**Publish once. Notify everywhere.**

ytRelay watches public YouTube channels and sends new-upload announcements to Discord, Telegram, or both.

![ytRelay workflow builder](docs/workflow-builder.png)

## Quick start

Install Git, Docker with Compose, and Python 3. Start Docker and run ytRelay.

```sh
git clone https://github.com/Aman00015/ytRelay.git
cd ytRelay
python scripts/init_env.py
docker compose up --build -d --wait
```

Use `python3` if your system uses that command for Python 3. The setup script generates a local `.env` with the workspace token and encryption key.

1. Open [http://localhost:5173](http://localhost:5173).
2. Copy `ADMIN_TOKEN` from `.env` into the workspace sign-in screen.
3. Click **Run test**, then open **Execution history**. A fresh workflow creates a dry-run preview.

[Watch the dry-run demo](docs/dry-run-demo.webm) · [See the execution details](docs/execution-details.png)

## Send a test notification

1. In **YouTube Trigger**, paste a public channel ID such as `UC_x5XG1OV2P6uZZ5FSM9Ttw` or its full `/channel/UC…` URL. Click **Resolve channel**. Handle URLs such as `/@example` require an optional `YOUTUBE_API_KEY`.
2. Connect either destination below. Make sure the destination is enabled, then click **Test connection** and look for the **[TEST]** message.
3. Edit the announcement in **Message Formatter** and click **Run test**. Open **Execution history** to see the result for each destination.

| Destination | What to enter |
| --- | --- |
| **Discord** | In the target channel, open **Edit Channel → Integrations → Webhooks**. Create a webhook and paste its URL into the Discord node. |
| **Telegram** | Create a bot with **@BotFather** and enter its token. Add the bot to the target channel as an admin with **Post Messages** permission. For the Chat ID, use the channel’s `@username` or numeric chat ID. For a personal chat, start the bot first and use the conversation’s numeric ID. |

## Automatically announce new uploads

For a local demo, install and sign in to ngrok. Start the tunnel from the repository root in a separate terminal. [Get ngrok](https://ngrok.com/)

```sh
ngrok http 8000 --inspect=false --traffic-policy-file scripts/ngrok-websub.yml
```

1. Set `PUBLIC_BASE_URL` in `.env` to the HTTPS origin shown by ngrok.
2. Apply the new setting with `docker compose up -d --force-recreate --wait backend`.
3. Open a workflow with a resolved channel and at least one enabled destination. Click **Activate** and wait for **Subscribed**.
4. Publish a new public video on a channel you control to test live delivery. Go to **Execution history** and look for a **WebSub** run.

Keep Docker and ngrok running during the demo. If a local port is taken, set `YTRELAY_API_PORT` or `YTRELAY_UI_PORT` in `.env` and use the new port when opening the tunnel or workspace.

## How it works

```mermaid
flowchart LR
  YT[Public YouTube channel] -->|WebSub or RSS fallback| API[FastAPI]
  API --> DB[(SQLite delivery queue)]
  DB --> Discord
  DB --> Telegram
  DB --> UI[React Flow execution history]
```

Google WebSub notifies ytRelay of uploads. RSS polling catches missed events. FastAPI records each video once per workflow, skips older uploads, and tracks delivery to Discord and Telegram separately. A retry targets the failed destination.

For continuous hosting, run one backend process with an always-running scheduler, an HTTPS callback, and persistent SQLite storage. Keep the admin token and encryption key in the backend environment. [Environment variables](.env.example)

## Development and verification

<details>
<summary>Run without Docker and run the tests</summary>

Use Python 3.12+ and Node.js 20.19+ or 22+. Start the API from the repository root.

```sh
python -m venv .venv
# Activate .venv, then install the backend dependencies.
python -m pip install -r backend/requirements-dev.txt
python -m uvicorn ytrelay.main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

Start the frontend in a second terminal.

```sh
cd frontend
npm ci
npm run dev
```

Run `python -m pytest -q` from `backend/`. Run `npm run lint` and `npm run build` from `frontend/`. Backend tests mock external services and include a [YouTube Atom fixture](backend/tests/fixtures/youtube_atom.xml).

</details>

Verified with live YouTube WebSub uploads and actual deliveries to Discord and Telegram. Docker startup, the dry-run flow, and the editor were also browser-tested.
