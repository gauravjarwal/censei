# Runbook

What can go wrong, what the user sees, and what to do. Every row was tried on the running system on 26 December 2026, unless it says otherwise.

## When something fails

| What fails | What the user sees | What to do |
|---|---|---|
| No model key | The start page names the key and the command that fixes it | Add the key, then `docker compose up -d api`. `restart` is not enough: it keeps the old settings |
| Wrong key | "The model provider rejected the key" (unit test) | The same |
| No credit left | "This account has no credit left" (unit test) | Add credit, or remove that key and use the free model |
| Provider is rate limited | The backup model answers. If that is refused too: "busy, try again in a minute" (unit test) | Nothing, or wait |
| Code sandbox is down | Lookups still work. A calculation gives a partial answer and says why | `docker compose up -d sandbox` |
| API is killed during a question | The page reconnects. About 16 seconds later the question is marked as failed, with "Ask again" | `docker compose up -d api` |
| Everything is restarted | Chats, files and memory are still there | Nothing |
| A user asks more than 20 questions a minute | "Please wait a minute" (integration test) | Change `QUESTIONS_PER_MINUTE` if it is too low |

## Where to look

- **One answer:** click its time and cost in the app. Every model call, tool call and result is there, from the `turn_steps` table.
- **Logs:** `docker compose logs api`. Each line is JSON with a `request_id`, which is also in the response's `X-Request-Id` header.
- **Many answers:** set `OTEL_EXPORTER_OTLP_ENDPOINT` and use any OpenTelemetry viewer.
- **Health:** `curl localhost:8000/health/ready`

## Backups

Not automated. The reports can always be loaded again, so only accounts and chats need saving, in two places:

```sh
docker compose exec -T db pg_dump -U censei -Fc censei > censei.dump
docker compose cp api:/app/workspace ./workspace-backup
```

To restore, stop the API, run the line below, and copy the workspace back. Tried on 26 December 2026 with a second database: every row came back.

```sh
docker compose exec -T db pg_restore -U censei -d censei --clean --if-exists < censei.dump
```

A production system would use the database host's automatic backups.

## Undo a release

Check out the earlier version and run `docker compose up --build`. If it had fewer migrations, first run `docker compose run --rm migrate alembic downgrade <revision>` with the newer version.
