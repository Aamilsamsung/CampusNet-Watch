# CampusNet Watch

Independent student-built Wi-Fi reliability monitoring and complaint dashboard for PES Electronic City. This is not an official university service. Metrics only appear when a monitoring agent sends real observations.

## Local setup

Python 3.10+ is required.

```bash
python -m pip install -r requirements.txt
export AGENT_TOKEN='replace-with-a-unique-long-random-secret'
export ADMIN_TOKEN='another-unique-long-random-secret'
python -m flask --app app run
```

On a laptop *connected to the affected Wi-Fi*, set `MONITOR_URL=http://localhost:5000` and the same `AGENT_TOKEN`, then run `python agent.py`.

## Render deployment

Deploy as a Python web service, with:
- Build: `pip install -r requirements.txt`
- Start: `gunicorn app:app --bind 0.0.0.0:$PORT`
- Health check: `/health`
- Environment: `AGENT_TOKEN`, `ADMIN_TOKEN`, `PYTHON_VERSION=3.11.11`

Keep secrets in Render environment settings, never GitHub. On Render Free, local SQLite storage is **ephemeral**: reports and complaints can disappear upon restart or redeploy. Migrate to persistent storage for reliable long-term monitoring.

## API

- `GET /` dashboard; `GET /health` health status
- `GET /api/status` public last-24-hours monitoring samples
- `POST /api/sample` requires `Authorization: Bearer $AGENT_TOKEN`
- `POST /api/complaint` public, max three submissions per hour per remote IP
- `GET /api/report` requires `Authorization: Bearer $ADMIN_TOKEN`; returns CSV

## Measurement caveats

Agent tests HTTPS reachability to `https://www.google.com/generate_204` once a minute. It does **not** measure Wi-Fi signal, ICMP packet loss, or reliably capture failures during internet outages, because unsent measurements aren't buffered yet. Missing checks are not counted as failures. No outgoing email is configured, and the planned sender `reports@campusnetwatch.in` requires domain verification. This prototype does not have an authenticated admin dashboard; CSV export is token-protected. Please do not submit sensitive personal information in complaints.
