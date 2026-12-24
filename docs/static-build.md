# Verify a clean static asset build

Start in a fresh checkout with no local `.env` file, `theme/static_src/node_modules/`,
`theme/static/css/dist/`, or `staticfiles/`. Use the Python and Node.js versions
in `.python-version` and `.nvmrc`. Create and activate a fresh Python virtual
environment, then install the pinned dependencies.

```sh
python -m pip install -r requirements-dev.txt
npm ci --include=dev --prefix theme/static_src
```

Build the production Tailwind CSS before collecting it with Django. Run the
same verification command as the `static-build` job from the repository root.

```sh
npm run build --prefix theme/static_src &&
python manage.py collectstatic --noinput --settings=portfolio_project.settings.static_build &&
python -m scripts.ci.verify_static_build
```

The build settings use the shared asset paths and WhiteNoise's
`CompressedManifestStaticFilesStorage`. The verifier checks the nonempty
`theme/static/css/dist/styles.css` and confirms the manifest resolves
`css/dist/styles.css` to an existing hashed file. It checks that Git ignores
both generated directories and tracks nothing under either one.

The same command loads production settings with synthetic values and blocks
database connections and outbound sockets. It runs Django's `check --deploy`
and fails on warnings other than `security.W005` and `security.W021`, which
correspond to the intentional single-host HSTS stage without preload. The
probe checks static storage parity, HTTPS redirects and headers, development
URL gating, and the admin and HTMX contact CSRF paths. The contact probe sends
the HTMX request header and checks the response marker on valid fragments.
Its forwarded HTTPS scenario simulates a trusted proxy. See the
[release checklist](../deployment_checklist.md) for the live ingress checks.
Run the command without a local `.env` file
because the production settings read that file during import.

## Build-time npm advisory triage

The dependencies in `theme/static_src/package-lock.json` run during Tailwind
builds in GitHub Actions, Render, and local development. The Tailwind pipeline
produces a stylesheet for Django to collect and WhiteNoise to serve. Gunicorn
does not execute these Node packages, and the site's browser scripts are
outside this dependency tree.

As of 2026-12-12 (M1-T10), `npm audit --include=dev --prefix theme/static_src`
reports zero vulnerabilities:

- `rimraf` was upgraded to `^6.1.4` (`rimraf@6.1.4`, `glob@14.0.9`,
  `minimatch@11.0.12`), clearing the `glob` and `minimatch` advisories
  (`GHSA-3g3m-2fjr-6pw4`, `GHSA-c6wh-w8c3-cv3g`, `GHSA-g3hv-75wg-m249`,
  `GHSA-c859-jr93-m5j4`) while preserving `build:clean` behavior on the pinned
  Node 24.24.0 runtime.
- `@tailwindcss/typography@0.5.20` still pins `postcss-selector-parser@6.0.10`,
  so `theme/static_src/package.json` applies an npm `overrides` entry
  (`@tailwindcss/typography` -> `postcss-selector-parser@^6.1.5`) that resolves
  to `6.1.6` deduped with `tailwindcss` and `postcss-nested`, clearing
  `GHSA-rj75-hqrm-r3gf` while producing byte-identical CSS. Recheck and remove
  the override when `@tailwindcss/typography` adopts a patched parser directly.

## Render build and runtime parity

Render's descending runtime precedence is `PYTHON_VERSION` > `.python-version`
(`3.13.18`) for Python, and `NODE_VERSION` > `.node-version` > `.nvmrc`
(`24.24.0`) > `package.json` `engines.node` for Node.js. Explicit
`PYTHON_VERSION` / `NODE_VERSION` env vars are optional when `.python-version`
and `.nvmrc` are present (with no `.node-version` override), though setting them
explicitly pins the dashboard configuration with highest precedence.

To ensure Render installs from the audited `theme/static_src/package-lock.json`
instead of running `npm install` via `manage.py tailwind install`, align the
Render build command to:

```sh
pip3 install -r requirements.txt &&
npm ci --include=dev --prefix theme/static_src &&
npm run build --prefix theme/static_src &&
python manage.py collectstatic --noinput
```

Verify the actual Python and Node.js versions printed in Render's deploy logs
match `.python-version` and `.nvmrc` before completing release smoke checks.
