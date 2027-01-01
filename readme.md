# Portfolio Website

This project is a personal portfolio website built to showcase my past and current projects. It provides an accessible and easy-to-navigate platform where visitors can explore my work and understand my development skills.  
The design is heavily inspired by Ram Maheshwari's Dopefolio project. Check him out at `https://www.rammaheshwari.com/`

## Table of Contents

- [Technology Stack & Rationale](#technology-stack--rationale)
- [Development Process & Challenges](#development-process--challenges)
- [Key Features & Functionality](#key-features--functionality)
- [Future Enhancements](#future-enhancements)
- [Why This Project?](#why-this-project)
- [Installation](#installation)
- [Usage](#usage)

## Technology Stack & Rationale

For this project, I carefully selected the following technologies based on their ability to meet the project's needs in terms of scalability, performance, and ease of use:

- **Django**: After completing **University of Helsinki open university courses in Python programming**, I was eager to apply my growing proficiency with the language. Django was selected for its robust backend structure, which allows easy management of future projects and scaling. Django’s security features and admin panel also make it ideal for managing content.
- **Tailwind CSS**: I learned Tailwind specifically for this project. Its utility-first approach to styling allowed me to write concise, reusable classes directly within the HTML templates. This made it simple to rapidly develop and customize the layout.
- **PostgreSQL**: Chosen for its strong support for relational data and seamless integration with Django’s ORM, PostgreSQL allowed me to efficiently set up the backend for data storage and scalability.
- **Backblaze B2**: Used for cloud storage of media files. Backblaze B2 provides a cost-effective and scalable solution for storing and serving media files, integrated with Django using the `django-storages` library.
- **HTMX**: Used for dynamic interactions without introducing a heavy frontend framework. For example, the contact form uses HTMX for partial updates (no full page reloads) while keeping the codebase simple and server-rendered.

## Development Process & Challenges

During the development of this project, I faced several challenges, each of which contributed to my growth as a developer:

1. **Database Setup & Permissions**  
   I had to learn about database structure and user permissions to effectively work with PostgreSQL and Django’s ORM. This involved reading extensive documentation and troubleshooting errors.

2. **Django–Tailwind Setup**  
   Setting up the integration between Django and Tailwind took time, particularly dealing with installation conflicts between Node.js and Python. Reinstalling Python and project dependencies resolved these issues.

3. **Contact Form (HTMX + reCAPTCHA)**  
   The contact form evolved into an HTMX-driven workflow with server-side validation and Google reCAPTCHA integration to reduce spam while keeping the UX smooth and minimizing custom JavaScript.

4. **Cloud Storage with Backblaze B2**  
   Integrating Backblaze B2 for media storage involved configuring the `django-storages` library and ensuring that media files are correctly uploaded and served from cloud storage.

These challenges helped me refine my problem-solving skills and gain a deeper understanding of Django’s systems.

## Key Features & Functionality

- Built with Django templates and Tailwind CSS, with minimal custom JavaScript.
- Fully responsive design for seamless use on both mobile and desktop.
- Database-driven backend using PostgreSQL to store and manage projects and their content.
- Cloud storage for media files using Backblaze B2, ensuring scalable and cost-effective storage.
- Contact form with partial-page updates using HTMX and spam protection via reCAPTCHA.

## Future Enhancements

While the current version of the portfolio is complete, I plan to add the following enhancements:

- **Expanded Project Display**  
  More projects will be added over time, with dynamic displays of each project stored in the database.

- **REST API**  
  I plan to develop a REST API to serve as a backend for future frontend projects, providing greater flexibility and scalability.

## Why This Project?

I chose to work on this project because I needed a platform to showcase my work in a live environment. This portfolio serves as a central hub for displaying my full-stack development skills and provides a solid foundation for future projects.

## Installation

Clone from `master` and create a task branch before editing.

```sh
git clone --branch master https://github.com/JesseVahlfors/Portfolio_project.git
cd Portfolio_project
```

Install **Python 3.13.18** (`.python-version`), **Node.js 24.24.0**
(`.nvmrc`; use the [matching Node release](https://nodejs.org/dist/v24.24.0/))
and **PostgreSQL 16** (Compose or native below). CI uses PostgreSQL 16.16.
Confirm the active runtimes with `python --version` and `node --version`.

### Obtain the pinned Python

[Python.org provides source archives for 3.13.18](https://www.python.org/downloads/release/python-31318/).
To use a prebuilt release on Windows, macOS or glibc Linux, download the
matching `cpython-3.13.18+20261211-<target>-install_only.tar.gz` from the
[Astral python-build-standalone release](https://github.com/astral-sh/python-build-standalone/releases/tag/20261211).
This is a third-party CPython build. Use the regular release archive and match
the target to your OS and CPU.

| OS | Target (x64 / ARM64) |
| --- | --- |
| Windows | `x86_64-pc-windows-msvc` / `aarch64-pc-windows-msvc` |
| macOS | `x86_64-apple-darwin` / `aarch64-apple-darwin` |
| Linux (glibc) | `x86_64-unknown-linux-gnu` / `aarch64-unknown-linux-gnu` |

Before extracting, compare the archive's full SHA-256 with the exact filename's
entry in the publisher's `SHA256SUMS` or the asset digest on the release.
Calculate it with `Get-FileHash -Algorithm SHA256` in PowerShell,
`shasum -a 256` on macOS, or `sha256sum` on Linux, passing the archive path.
Stop on a mismatch. Extract with `tar -xzf` followed by the archive path,
from a directory outside the checkout where you will keep the runtime. Use
`python/python.exe` on Windows or `python/bin/python3` on macOS and Linux
to run `--version` and create the environment. Keep the extracted runtime
in place while using the virtual environment.

### Install dependencies and build

Use the verified Python executable for `python -m venv .venv` if it is
available on `PATH`. Otherwise invoke its full path with those same arguments.

On Linux or macOS:

```sh
source .venv/bin/activate
```

On Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

If activation is unavailable, use `.venv/Scripts/python.exe` on Windows or
`.venv/bin/python` on Linux and macOS in place of `python`. Use
`python -m ruff check` in place of `ruff check` in that case. In PowerShell,
use `npm.cmd` if shell policy blocks `npm.ps1`.

From the repository root, before creating `.env`:

```sh
python -m pip install -r requirements-dev.txt
python -m pip check
npm ci --include=dev --prefix theme/static_src
npm run build --prefix theme/static_src
python manage.py collectstatic --noinput --settings=portfolio_project.settings.static_build
python -m scripts.ci.verify_static_build
```

Stop if a command fails. The verifier checks the CSS, hashed manifest target,
Git ignore rules, and production settings with synthetic values and blocked
service access. Repeat the full [clean static build](docs/static-build.md) in
a fresh checkout. Leave generated Tailwind CSS and `staticfiles/` untracked.

## Local PostgreSQL and tests

Copy `.env.example` to `.env` for development (`cp .env.example .env` in a
POSIX shell or `Copy-Item .env.example .env` in PowerShell). Use only local
credentials. The test settings skip reading `.env`.

### Docker Compose (PostgreSQL 16)

```sh
docker compose config --quiet
docker compose up -d --wait
docker compose exec db psql -U portfolio_dev -d portfolio_dev -c "SHOW server_version;"
```

The service uses the `postgres:16` image and listens on `127.0.0.1:55432`.
On the first start with an empty volume, it creates both the development and
test databases and roles. Use `docker compose down` when done to retain the data
and stop the service. When using Compose, leave the example database values
and the default test port in place.

### Native PostgreSQL (PostgreSQL 16)

Start a local PostgreSQL 16 server listening on loopback. From the repository
root, open `psql` as a local PostgreSQL administrator, connected to the
`postgres` database, and provision the roles and databases once:

```sql
SHOW server_version;
CREATE ROLE portfolio_dev LOGIN PASSWORD 'portfolio-dev-only';
CREATE DATABASE portfolio_dev OWNER portfolio_dev;
\i docker/postgres/init-test.sql
```

Set `DATABASE_PORT` in `.env` to the native server's port. Set the test port
in the shell as well. For example, on Linux or macOS:

```sh
export TEST_DATABASE_PORT=5432
```

On Windows PowerShell:

```powershell
$env:TEST_DATABASE_PORT = "5432"
```

### Run development and verification commands

With either database option, use the development settings and local `.env`:

```sh
python manage.py check
python manage.py migrate --noinput
python manage.py runserver
```

Open `http://127.0.0.1:8000/`. To rebuild CSS when templates change, run
`python manage.py tailwind start` in a separate terminal with the same virtual
environment and Node on `PATH`. In VS Code, select the `.venv` interpreter
with **Python: Select Interpreter** before running the tasks and keep Node on
VS Code's inherited `PATH`. The **Deployment Commands** task prepares local
assets and migrates the local development database with development settings.
See the [release checklist](deployment_checklist.md) for Render releases.

Run the suite and repository checks from the root:

```sh
python manage.py check --settings=portfolio_project.settings.test
python manage.py makemigrations --check --dry-run --settings=portfolio_project.settings.test
python -m pytest --cov --cov-report=term-missing -o verbosity_subtests=1
ruff check
python -m unittest discover -s scripts/ci -p '*_tests.py' -v
python scripts/validate_review_protocol.py
python -m unittest discover -s scripts/tests -v
python -m scripts.ci.check_docs
```

Both pytest and `python manage.py test` select the dedicated test settings.
Clear any alternate `DJANGO_SETTINGS_MODULE` and inherited `PG*` variables
before running tests. Test settings accept a loopback `TEST_DATABASE_HOST`
(`127.0.0.1` or `::1`) and `TEST_DATABASE_PORT`, defaulting to
`127.0.0.1:55432`. The synthetic test role creates and drops
`test_portfolio_test`. Reserve the test role and database names for this workflow.
Tests use temporary media, in-memory email and mocked reCAPTCHA responses.
Coverage reports first-party lines and branches and is informational.

### GitHub Actions

[`checks.yml`](.github/workflows/checks.yml) runs `django-postgres`,
`static-build`, and `lint-and-docs` when PRs into `master` open, reopen, or
synchronize and when commits are pushed to `master`.
[`pr-format.yml`](.github/workflows/pr-format.yml) runs `pr-format` on the same
PR events and also when PR metadata is edited. It validates
the first standalone closing reference against an open issue with the matching
task ID. Any additional closing reference must target a distinct open review
finding in this repository that is explicitly incorporated into the primary
task's acceptance criteria. The active ruleset requires all four checks before
merge. See [AGENTS.md](AGENTS.md) for branch protection and the independent
review rules.

`django-postgres` runs pytest with two workers. Each worker uses a dedicated
PostgreSQL login, test database, and temporary media directory. The job reports
combined line and branch coverage. The local command above runs serially with
the standard test role.

The workflow regression suite checks that PR edits trigger only `pr-format`
and rejects hardcoded Windows virtual environment paths in VS Code tasks.
The documentation check scans prose in this README, the
deployment checklist, and Markdown under `docs/`. Keep template syntax
and placeholder examples in Markdown code spans or blocks.

## Usage

This portfolio website will automatically display your projects in a grid layout, showcasing each project with basic descriptions. You can add or modify your projects through Django’s admin panel after setting up the database.

To add a new project, log into the admin panel at `http://127.0.0.1:8000/admin/` and add the project details.
