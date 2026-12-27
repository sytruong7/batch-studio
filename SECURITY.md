# Security Policy

## Supported versions

Only the latest release on the `main` branch receives security fixes.

## Reporting a vulnerability

Please do **not** open a public issue for a security problem. Use GitHub's private reporting instead: on <https://github.com/sytruong7/batch-studio>, open the **Security** tab and choose **Report a vulnerability**.

Include what you found, how to reproduce it, and which edition (R or Python) and version you used. You should get a reply within a week.

## Deployment notes

Batch Studio runs programs on the machine it is started on, as the user who started it. On a shared server:

- Set `BATCH_STUDIO_SERVER_ROOTS` (or `--server-roots`) so users can only open study folders under the listed roots.
- Set `BATCH_STUDIO_ALLOWED_HOSTS` to the public proxy hostnames to enable host and origin checks on hosted deployments.
- Where the request checks are on, another site cannot show the app in a frame. Browsers mark such page loads only over HTTPS or on `localhost`. Hosts such as Posit Connect may frame the app.
- Put it behind your organisation's authentication: Posit Connect, or a reverse proxy that signs users in and sets a trusted user header (`BATCH_STUDIO_USER_HEADER`). The proxy must strip that header from client requests.
- See `r/docs/deployment.md` and `python/docs/deployment.md` for the settings each edition supports.
