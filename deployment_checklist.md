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
- Verify the HTTPS scheme Django will receive before releasing behind Render.
  [Render terminates TLS at its edge](https://render.com/docs/web-services#connecting-from-the-public-internet)
  and forwards HTTP to the app. A successful public redirect does not establish
  how the service receives `X-Forwarded-Proto`. Confirm that every path to
  Gunicorn, including the custom domain via Cloudflare, the Render hostname
  and any private ingress, prevents untrusted clients from supplying that
  header as received by Django. The trusted ingress must replace client
  values, including repeated or comma-separated values, with the verified
  scheme. Confirm untrusted clients cannot bypass that ingress. See
  [Django's proxy requirements](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header).
  Check Gunicorn's effective forwarded-header settings too, because it can
  set the WSGI scheme before Django sees the request.
- Leave `TRUST_X_FORWARDED_PROTO` off until that boundary is verified. For
  a verified boundary, set `TRUST_X_FORWARDED_PROTO=True` in the authorized
  release and confirm Django sees edge HTTPS as secure before relying on
  `SECURE_SSL_REDIRECT` (default `True`). An HTTP upstream with neither a
  trusted scheme nor native HTTPS can loop with Django's redirect enabled.
  `SECURE_SSL_REDIRECT=False` lets a verified edge own redirects, but does
  not tell Django to treat the request as secure or send HSTS. Review the
  scheme and HSTS plan with Jesse before releasing if the boundary is unresolved.
- Start HSTS with `SECURE_HSTS_SECONDS=3600`. Keep
  `SECURE_HSTS_INCLUDE_SUBDOMAINS` and `SECURE_HSTS_PRELOAD` off during this
  stage. `CSRF_TRUSTED_ORIGINS` defaults to the canonical HTTPS origin.
  Configure legitimate additional origins explicitly if needed.
- Trigger the manual release only after authorization. Check the release logs,
  public pages and project links, CSS and uploaded images, and Django admin.
  Verify HTTP and apex redirects reach the canonical HTTPS site without
  looping, the expected HSTS header is `max-age=3600`, CSRF and session cookies
  carry `Secure`, and both development URL prefixes return 404 on HTTPS.
  Verify the contact form and admin login on the canonical HTTPS hostname.
  Verify any changed integration using the agreed production smoke checks.
  Record the released SHA and the result in the release record.
