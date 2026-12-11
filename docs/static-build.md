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

The same command loads the production settings with synthetic values, runs
Django's `check` with database connections and outbound sockets blocked, and
compares the effective production staticfiles backend with the build backend.
Run it without a local `.env` file because the production settings read that
file during import.
