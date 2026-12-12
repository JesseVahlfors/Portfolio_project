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
URL gating, and the admin and contact CSRF paths. Its forwarded HTTPS scenario
simulates a trusted proxy. See the [release checklist](../deployment_checklist.md)
for the live ingress checks. Run the command without a local `.env` file
because the production settings read that file during import.

## Build-time npm advisory triage

The dependencies in `theme/static_src/package-lock.json` run during Tailwind
builds in GitHub Actions, Render, and local development. The Tailwind pipeline
produces a stylesheet for Django to collect and WhiteNoise to serve. Gunicorn
does not execute these Node packages, and the site's browser scripts are
outside this dependency tree.

As of 2026-12-12, these Moderate findings remain:

- `@tailwindcss/typography@0.5.20` pins `postcss-selector-parser@6.0.10`.
  Typography supports Tailwind 3.4, but its latest release still requires that
  exact parser. Tailwind and `postcss-nested` separately resolve to patched
  parser copies. An excessively large selector can exhaust build CPU
  ([GHSA-rj75-hqrm-r3gf](https://github.com/advisories/GHSA-rj75-hqrm-r3gf)).
  Build inputs come from repository CSS, configuration, and scanned templates.
  Recheck when Typography adopts a patched parser. The audit's proposed
  Typography downgrade would fall outside the declared dependency range.
- `rimraf@5.0.10` pulls in `glob@10.5.0` and `minimatch@9.0.9`.
  Within the declared ranges, no patched versions cover the remaining
  Glob [cancellation](https://github.com/advisories/GHSA-3g3m-2fjr-6pw4)
  and [absolute ignore](https://github.com/advisories/GHSA-c6wh-w8c3-cv3g)
  cases or the Minimatch
  [pattern amplification](https://github.com/advisories/GHSA-g3hv-75wg-m249)
  and [escape](https://github.com/advisories/GHSA-c859-jr93-m5j4) cases.
  The build calls Rimraf with a fixed relative directory and globbing disabled.
  Treat any future change to that command or its inputs as a reason to revisit
  the assessment. Recheck the ranges during the next compatible tooling update.
