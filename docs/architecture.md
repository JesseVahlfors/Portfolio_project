# Architecture

The portfolio is a server-rendered Django application. See [local setup and
verification](../readme.md#installation) for the development workflow and
[the release checklist](../deployment_checklist.md) for the Render boundary.

## Requests and content

- [Project URL routing](../portfolio_project/urls.py) delegates the portfolio
  pages to [home](../home/urls.py), exposes Django admin, and mounts the JSON
  parser and compression demos as separate apps.
- [Home views](../home/views.py) query `Profile` and `Project` through the ORM.
  The homepage shows featured projects, while the project index and slug-based
  detail route display the project catalog. Django admin manages the stored
  content. PostgreSQL 16 holds relational data and Django migrations define
  schema changes.
- Django templates render complete pages. HTMX posts the contact form and
  swaps the returned form fragment. Server-side validation, reCAPTCHA and
  email delivery sit behind the contact view.

## Assets and settings

- Tailwind compiles the theme CSS with Node.js. `collectstatic` gathers
  application and third-party assets. In production, WhiteNoise serves
  fingerprinted static assets using compressed manifest storage.
- Uploaded media has a separate storage backend. Development writes to the
  local filesystem, tests use a temporary directory, and production uses
  Backblaze B2 through django-storages' S3-compatible backend.
- [Settings modules](../portfolio_project/settings/) separate shared
  configuration, local development, tests, static build and production. Render
  runs the WSGI application with Gunicorn. Production service configuration and
  credentials are supplied by the environment.

## Testing boundaries

The PostgreSQL suite exercises requests, models, forms, uploads and isolated
test startup. External contact verification uses mocks and test email is kept
in memory. The static job builds actual assets and probes production settings
with synthetic values and blocked service connections. CI reports coverage and
also checks migration drift, workflow regressions, lint and governed docs.
Live storage, SMTP, reCAPTCHA and deployment behavior are verified separately
under the applicable release authorization.
