# Railway is a legacy cold backup

Production moved from Railway to a dedicated OVH host on 2026-12-01.
Railway is no longer the place that serves the API or the workers.

Keep Railway as a cold backup only:

- Do not point new deploys, DNS, or client traffic at Railway.
- Do not delete the Railway project, its `railway/*.toml` files, or its
  environment as part of documentation cleanup. Removing the backup is an
  operations decision, not a docs change.
- Runbooks that tell you to restart a Railway service, run `railway connect`,
  or wait for Railway to redeploy on push are historical. They are marked
  LEGACY and are not the current procedure.

**POR VERIFICAR:** whether the Railway project is still running, scaled to
zero, or only retaining data and images; which Railway environment variables
are still required for the cold backup; and the exact steps to bring that
backup online if the OVH host is lost. None of that is in this repository.
