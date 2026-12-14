# Upgrading an existing project

Back up persistent data and check which migrations apply before rebuilding an
existing stack.

- **Database settings.** Use `DB_DATABASE` and `DB_USERNAME` in application
  configuration and environment files. Update callers that still read the former
  `DB_NAME` or `DB_USER` settings.
- **Compose project name.** Production uses the explicit `name` in `ship.json`.
  If a deployment used the old `-production` suffix, stop the old stack and
  adopt or migrate its volumes before starting the new project. Development and
  production stacks on the same daemon need distinct project names.
- **PostgreSQL.** The bundled image uses PostgreSQL 18 and its data mount layout.
  Migrate a PostgreSQL 17 database with a supported upgrade or dump and restore.
- **Background processes.** Declared `processes` run in production. Use a
  development override or run the command explicitly in development. The Celery
  service starts a worker. Add a Beat process when the application needs scheduling.
- **Release manifests.** Deployment tools should read the
  [shared release contract](https://github.com/ship-ecosystem/spec/blob/main/docs/release-contract.md).
  In particular, image entries use `ref`, and images that the release pins by
  digest require registry access on the deployment host.
- **Generated files.** Move any old `ship/` directory aside, run `ship init`,
  and reapply your customizations under `docker/ship/`. Update Compose override
  paths before rebuilding. Use `ship init --force` to replace an edited
  Dockerfile after reviewing your changes.
- **Configuration.** Replace `publishPorts` with explicit development and
  production lists in `portPublishing`. Use `postgres` for the PostgreSQL
  provider in `services`, `additionalServices`, and `serviceNames`. Refresh
  the Dockerfile before enabling `appVolumes` in an existing project.

## Refreshing a published Dockerfile

`ship doctor` shows the installed Python Ship version and the version that
published the project's files. `ship init` preserves an existing
`docker/ship/Dockerfile`. Review or back up local customizations, then use
`ship init --force` to republish the current templates. Reapply any edits
you still need and run `ship up` to rebuild.

The current development Dockerfile installs `libatomic1` when Playwright
is selected. Refresh older templates if the Playwright Python driver
cannot load `libatomic.so.1`.

## Reviewing environment settings

Use the `.env`, `.env.example`, and `.env.production` tables printed by
`ship init` to review changes. Add production credentials where required
and check published ports in `ship.json` before deploying. Run `ship check`
to validate the configuration and both Compose models.
