# Clean copy

26 December 2026, on a Mac with Docker 29.9 and Compose 5.5.

**What was done:** only the files that git would hold were copied to an empty folder. No key, no virtual environment and no database came along. Every image was built with `--no-cache`, then started with new, empty volumes.

| Step | Result |
|---|---|
| Build all three images | 33 seconds. Base images and downloaded Python packages were already on the machine, so the first build elsewhere takes longer |
| `docker compose up` until every service is healthy | 10 seconds, including migrations and loading all three reports |
| Open the app without a key | The start page says that only the model key is missing |
| Add a key as the page said, with `restart` | **Not picked up.** The page's advice was wrong. It now says `docker compose up -d api` |
| Add a key with `docker compose up -d api` | Picked up. A made-up key was used, so no question was answered in this copy |

**Not tried:** Linux, Windows, or a machine that has never built the project.
