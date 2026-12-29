# Operations (OVH)

Production API and workers run on a dedicated OVH host as of 2026-12-01.
Railway is a legacy cold backup. See [RAILWAY.md](RAILWAY.md).

| Document | What it covers |
| --- | --- |
| [DEPLOY.md](DEPLOY.md) | How a release is built and applied on the OVH host, and the git-access prerequisite |
| [ROLLBACK.md](ROLLBACK.md) | Rolling an app release back, plus the lab-only Railway cutover notes |
| [BACKUPS.md](BACKUPS.md) | Backup mechanisms that exist in the repo, and what is not confirmed on OVH |
| [PROXY-TLS.md](PROXY-TLS.md) | Edge proxy and TLS: what the repo contains vs what the host actually uses |
| [MONITORING.md](MONITORING.md) | Health endpoints, Sentry, the uptime workflow, and alerts that still need confirmation |

These pages are written from this repository and from two internal drafts
(a Railway→OVH cutover runbook rehearsed only in a lab, and a 2026-12-02 OVH
deploy note). Anything those sources do not confirm is marked **POR VERIFICAR**.
Do not treat a POR VERIFICAR item as a procedure.

Older runbooks under `docs/` that describe Railway deploys are marked
**LEGACY** at the top and point here. They are kept on purpose.
