# ytRelay

**Publish once. Notify everywhere.**

ytRelay watches public YouTube channels and sends new-upload announcements to Discord, Telegram, or both.

![ytRelay workflow builder](docs/workflow-builder.png)

## Public evaluator demo

Enable `PUBLIC_DEMO_MODE=true` to open the builder directly in an anonymous workspace. The Blender channel is ready to use by default. Evaluators can drag the nodes, resolve a different public channel, edit and preview the announcement, configure their own Discord and Telegram destinations, and inspect test runs and processing steps in **Execution history**. Direct channel IDs and `/channel/…` URLs use YouTube's public feed. Handle URLs require the optional YouTube API key.

- Open the **Discord** node to enter a webhook URL or the **Telegram** node to enter a bot token and chat ID. **Save workflow** stores the credentials encrypted in the current workspace. **Test connection** saves pending edits and queues a test for that destination. Your credentials take precedence over a server-provided demo destination for that platform. **Remove credentials** clears your saved connection on the next save. If a server destination is available, the button reads **Use demo destination**.
- **Run test** queues a synthetic upload for all enabled destinations. The editor shows actual processing and provider results. Unconfigured destinations, a disabled live-delivery switch, or an exhausted quota can result in a dry run with the rendered template. Live demo notifications use a fixed announcement, a YouTube link, and a thumbnail. Each live run reserves quota before sending, and each enabled destination is attempted once.
- **Start monitoring** records the current upload baseline and requests a temporary Google WebSub subscription. Watch for **Subscribed** before testing a new upload. RSS can pick up a missed upload, including one whose unsigned callback arrives before the upload is visible in the public feed. **Stop monitoring** or expiration releases the subscription when no other workflow needs it.
- **Settings → Reset Demo Workspace** restores the example and clears the workspace's execution history. Reset keeps the existing live-test quota for that browser. Workspaces expire after 30 minutes without actions by default. Active monitoring has its own deadline, also 30 minutes by default.

The default live limits are three synthetic runs per browser in a rolling hour and 30 total live runs per UTC day across all visitors and upload sources. Each workspace can monitor one channel. Five monitoring slots are available across the demo, so a busy demo can still run synthetic tests. The admin API still requires its private bearer token in demo mode.

## Deploy on Render

Use one Docker web service for the frontend, API, WebSub callback and background scheduler. The free plan is suitable for an interactive evaluation with dry runs. For sustained monitoring or live delivery with durable quotas, use one paid web-service instance with a persistent disk at `/data` after approving the cost. [Render web services](https://render.com/docs/web-services) · [Persistent disks](https://render.com/docs/disks)

### Dashboard steps

1. Push the updated repository to the GitHub branch you want to deploy. Include `Dockerfile`, `.dockerignore`, and `render.yaml`. Keep local `.env` files out of Git.
2. Generate a Fernet key locally with `python -c "from secrets import token_urlsafe; print(token_urlsafe(32) + '=')"`. Save the value privately, including the final `=`. Keep the same key across redeploys for any existing encrypted private connections.
3. In the [Render dashboard](https://dashboard.render.com/), choose **New → Blueprint**, connect the repository, and select the branch with `render.yaml`. The Blueprint provisions a single **Free** Docker web service, sets the health check to `/health`, and generates `ADMIN_TOKEN`. Enter the generated **Fernet key** for `ENCRYPTION_KEY` when prompted, then deploy. [Render Blueprints](https://render.com/docs/infrastructure-as-code)
4. Open the service's **Environment** page. Set `DEMO_LIVE_DELIVERY_ENABLED=true` and choose **Save and deploy** to allow live delivery with credentials entered by each visitor. To offer a shared demo destination as well, set the optional `DEMO_*` credentials using a dedicated test channel. Leave the live-delivery switch off for a dry-run-only deployment.
5. Wait for the service to show **Live**, then open its assigned HTTPS URL in a private browser window. Visit `/health` and confirm it returns `{"status":"ok"}`. On the homepage, look for **Public Demo** and the example workflow. Run a test, inspect the result in **Execution history**, and check any dedicated destinations whose configured delivery reports **Delivered**.
6. To verify WebSub on the deployed service, use a public test channel you control. Resolve it, click **Start monitoring**, wait for **Subscribed**, then publish a genuinely new public upload. Inspect its source and delivery results in history. RSS can pick up an upload even if Google's push does not arrive within the monitoring session.
7. Share the single HTTPS homepage URL with evaluators. If configuring the service manually instead of using the Blueprint, select **New → Web Service → Docker**, leave **Root Directory** at the repository root, set **Dockerfile Path** to `./Dockerfile` and **Health Check Path** to `/health`, and leave **Docker Command** blank. Add the same environment variables yourself and generate `ADMIN_TOKEN` with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

### Render environment

| Variable | Value |
| --- | --- |
| `PUBLIC_DEMO_MODE` | `true` for the evaluator site. Set `false` for the private workspace. |
| `PUBLIC_BASE_URL` | Leave unset to use Render's assigned HTTPS URL in demo mode. Set a bare HTTPS origin for a custom domain. |
| `ADMIN_TOKEN` | Private bearer token with at least 24 characters. The Blueprint generates it. |
| `ENCRYPTION_KEY` | Required Fernet key generated in step 2. |
| `DATA_DIR` | `/data` in the image. Attach the approved persistent disk at this path to preserve SQLite. |
| `YOUTUBE_API_KEY` | Optional. Enables `/@handle` lookup. |
| `POLL_INTERVAL_MINUTES` | `15` by default when the database is first created. |
| `DEMO_DEFAULT_YOUTUBE_CHANNEL_ID` | `UCSMOQeBJ2RAnuFungnQOxLg` (Blender). Replace with another public channel ID if needed. |
| `DEMO_DISCORD_WEBHOOK_URL` | Optional webhook URL from your dedicated Discord test channel. |
| `DEMO_TELEGRAM_BOT_TOKEN` | Optional token from BotFather for your dedicated test bot. Set alongside `DEMO_TELEGRAM_CHAT_ID`. |
| `DEMO_TELEGRAM_CHAT_ID` | Numeric chat ID or `@channelusername` for your Telegram test channel. |
| `DEMO_LIVE_DELIVERY_ENABLED` | `false` by default. Set `true` for live delivery to visitor-configured and preconfigured demo destinations. |
| `DEMO_MAX_TEST_RUNS_PER_HOUR` | `3` synthetic live runs per browser session. |
| `DEMO_MAX_LIVE_RUNS_PER_DAY` | `30` shared live runs per UTC day, including genuine uploads. |
| `DEMO_SESSION_TTL_MINUTES` | `30` minutes of workspace inactivity and the maximum per monitoring activation. |
| `DEMO_MAX_MONITORING_SUBSCRIPTIONS` | `5` concurrent public monitoring slots across visitors. |
| `DEMO_MUTATIONS_PER_MINUTE` | `30` public write requests per session per minute, with a shared service-wide limit as well. |
| `REQUIRE_WEBSUB_SIGNATURE` | `false` by default. Unsigned callbacks must be corroborated by YouTube's public feed for demo runs. Set `true` to require a valid signature for every WebSub event. |

Render supplies `PORT`. The Docker image binds to `0.0.0.0` and runs one Uvicorn worker. Keep Render's instance count at one with SQLite. `PUBLIC_BASE_URL` is used for the WebSub callback, and browser API requests stay on the same origin. [Render runtime environment](https://render.com/docs/environment-variables)

### Free tier and credential revocation

Render Free spins down after 15 minutes without inbound traffic. A subsequent request can take about a minute to wake it. The scheduler only runs while the service is awake. Free-tier storage is ephemeral, so restarts, redeploys, and spin-downs can clear workspaces, WebSub state, queued runs, and quota counters. A paid service with a disk mounted at `DATA_DIR` keeps the SQLite state and runs the scheduler continuously. [Render Free limitations](https://render.com/docs/free) · [Persistent disks](https://render.com/docs/disks)

After the assessment, change `DEMO_LIVE_DELIVERY_ENABLED` to `false` on the Render **Environment** page and choose **Save and deploy**. If you configured shared demo credentials, delete the dedicated webhook under **Server Settings → Integrations → Webhooks**. In Telegram, open **@BotFather → /mybots → your test bot → API Token → Revoke current token** and remove the bot from the test channel. Remove the three shared destination credentials from Render and redeploy. Evaluators can clear their own credentials by resetting the demo workspace, and synthetic dry runs can still use the workflow. [Discord integrations](https://support.discord.com/hc/en-us/articles/360045093012-Server-Integrations-Page) · [Telegram BotFather](https://core.telegram.org/bots/features#botfather)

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

## Send a test notification in the private workspace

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

To check the production image locally, run `docker build -t ytrelay-render .` and `docker run --rm -p 127.0.0.1:10000:10000 -e PUBLIC_DEMO_MODE=true ytrelay-render`. Open `http://localhost:10000` in a fresh browser context for the evaluator experience. The loopback demo can resolve YouTube channels and run synthetic dry runs. WebSub activation requires a public HTTPS callback.
