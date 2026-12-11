# Verify a clean static asset build

Start in a fresh checkout with no local `.env` file, `theme/static_src/node_modules/`,
`theme/static/css/dist/`, or `staticfiles/`. Use the Python and Node.js versions
in `.python-version` and `.nvmrc`. Create and activate a fresh Python virtual
environment, then install the pinned dependencies.

```sh
python -m pip install -r requirements.txt
npm ci --include=dev --prefix theme/static_src
```

With both installs complete, build the production Tailwind CSS before collecting
it with Django.

```sh
npm run build --prefix theme/static_src &&
python manage.py collectstatic --noinput --settings=portfolio_project.settings.static_build
```

The build settings use the shared asset paths and WhiteNoise's
`CompressedManifestStaticFilesStorage`. They require no database server, cloud
storage, SMTP service, or credentials.

Check that `theme/static/css/dist/styles.css` is nonempty and that the `paths`
object in `staticfiles/staticfiles.json` maps `css/dist/styles.css` to an existing
hashed file under `staticfiles/`. Both build directories are ignored by Git.

```sh
git check-ignore -v theme/static/css/dist/styles.css staticfiles/staticfiles.json
git ls-files -- theme/static/css/dist/ staticfiles/
```

The first command should report an ignore rule for each file. The second should
produce no output.
