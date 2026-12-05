# CampusNet Watch

Independent Wi-Fi monitoring and issue reporting for PES University, Electronic City. The dashboard shows observations from one monitoring device on the campus network.

## Run locally

Requires Python 3.10 or newer. Install the dependencies with `python -m pip install -r requirements.txt`. Set `AGENT_TOKEN` and `ADMIN_TOKEN` to separate, randomly generated secrets and run `python -m flask --app app run`. Generate each secret with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. The local database defaults to `campus.db`. The app upgrades the original SQLite schema in place.

## Start the campus probe

Use one Windows laptop or Linux device with NetworkManager connected to the campus Wi-Fi. Keep it awake. Set the following environment variables in PowerShell, replacing the placeholders with the exact SSID and the agent secret configured in Render.

```powershell
$env:MONITOR_URL = "https://campusnet-watch.onrender.com"
$env:MONITOR_SSID = "Exact campus Wi-Fi SSID"
$env:AGENT_TOKEN = "agent secret from Render"
python agent.py
```

On Linux, set the same variables with `export`. On Windows, enable location access if the OS requires it for `netsh wlan show interfaces`. Disconnect other internet uplinks to ensure the device routes measurements through Wi-Fi. If needed, `--once` runs one measurement and `--no-speed` disables download traffic. For a local app on the same device, use `http://127.0.0.1:5000`.

The agent checks HTTPS reachability and response time each minute. It records the connected SSID and adapter-reported signal when available. Every 15 minutes it attempts a 2 MB Cloudflare download, which measures throughput to that endpoint. It uploads immediately at startup, then every 10 minutes to allow the database to idle between batches. It holds observations in a local SQLite queue through internet outages and retries upload with their original timestamps. Offline measurements appear after connectivity returns. The dashboard shows recent data, observed availability, and coverage separately. The charts describe that device's connection and internet path.

## Deploy on Render

The existing Python service builds with `pip install -r requirements.txt` and starts with `gunicorn app:app --bind 0.0.0.0:$PORT`. Use `/health` as the health check. Set `DATABASE_URL` to a persistent PostgreSQL database such as Neon and set distinct `AGENT_TOKEN` and `ADMIN_TOKEN` values. Enter secrets in Render's Environment settings. The app requires PostgreSQL on Render and initializes its schema at startup. For older deployments, export any legacy SQLite records before moving platforms if that file is still available.

## Administration and email

Enter the admin token in the dashboard to review, resolve and reopen reports or download network measurements as CSV. The token stays in page memory until sign-out or reload. Public reports are limited to three per hour per source and their content is visible only to administrators.

Email starts disabled. To enable it, set `EMAIL_ENABLED=true`, `RESEND_API_KEY`, `EMAIL_FROM` (a sender on a domain you verified with Resend) and `EMAIL_TO` (one approved recipient). An administrator must confirm each send in the dashboard. The service reserves one attempt per UTC day and sends only aggregate counts. The provider's acceptance and recipient delivery are separate events.

## API and data retention

- `GET /`, `GET /health`, `GET /api/status` serve the dashboard, database health, and 24 hours of recorded observations.
- `POST /api/sample` requires the agent token. Legacy clients can still send `ok` and `ms`.
- `POST /api/complaint` accepts an issue description and returns a reference ID.
- `GET /api/admin/issues`, `PATCH /api/admin/issues/<id>`, `GET /api/report`, and `POST /api/admin/digest` require the admin token.
- Sample ingestion trims measurements older than 30 days. Issue submission trims resolved reports older than 90 days from submission.
