# Deployment checklist

## Before requesting review

- Start from current `master` on a task branch. Open one PR to `master` and
  record migration and Render impact in its template.
- Set up local PostgreSQL 16 and the pinned tools using the
  [README](readme.md#installation). Run the applicable checks and run the
  [clean static build](docs/static-build.md) in a checkout without `.env`.
  Include new migration files with the model changes that require them.
- Stage explicit paths with `git add -- path/to/file` and review
  `git diff --cached`. Keep `.env`, local media, `node_modules/`, generated
  Tailwind CSS and `staticfiles/` out of the commit.
- Wait for all four required checks and independent review. Jesse verifies the
  final squash message and squash-merges under the
  [repository rules](AGENTS.md).

## Owner-authorized Render release

A merge into `master` integrates changes. Auto-deploy is disabled during the
refresh. Jesse explicitly authorizes each production release and any change
to auto-deploy.

- Confirm the selected reviewed `master` commit, the service branch and the
  configured build, migration and start commands in Render. Check the target
  runtime against `.python-version` and `.nvmrc` and verify PostgreSQL 16.
  Confirm the actual runtime in the new release logs.
- The recorded service setup installs production requirements, installs and
  builds Tailwind through Django, then runs `collectstatic --noinput` in the
  build. The pre-deploy step runs `python manage.py migrate` and the start
  command is `gunicorn portfolio_project.wsgi:application`. Verify settings
  in Render before relying on them. Use the local verification commands in the
  README for development and CI.
- Review migration and rollback implications before releasing. If the release
  changes the schema or data, confirm the applicable database backup and
  recovery plan with Jesse.
- Trigger the manual release only after authorization. Check the release logs,
  public pages and project links, CSS and uploaded images, and Django admin.
  Verify any changed integration using the agreed production smoke checks.
  Record the released SHA and the result in the release record.
