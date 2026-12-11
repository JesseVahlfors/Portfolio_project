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

1. Clone this repository:

   ```bash
   git clone https://github.com/JesseVahlfors/Portfolio_project.git
   cd Portfolio_project
   ```

2. Create and activate a virtual environment:

   ```bash
   python -m venv venv
   ```

   On Windows:

   ```bash
   venv\Scripts\activate
   ```

3. Install the Python dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4.  Configure the environment variables:

   Create a `.env` file based on `.env.example` and fill in the required values. The example file documents the environment variables used by the application.

5. Install the frontend dependencies:

   ```bash
   python manage.py tailwind install
   ```

6. See [Local PostgreSQL and tests](#local-postgresql-and-tests), then run:

   ```bash
   python manage.py migrate
   ```

7. Start the Tailwind CSS development watcher:

   ```bash
   python manage.py tailwind start
   ```

8. In a separate terminal, start the Django development server:

   ```bash
   python manage.py runserver
   ```

9. Visit `http://127.0.0.1:8000/` in your browser to view the portfolio.

## Local PostgreSQL and tests

Use either PostgreSQL setup below with a local or disposable instance. For
development, copy `.env.example` to `.env`. The test settings skip reading `.env`.

### Docker Compose (PostgreSQL 16)

```bash
docker compose up -d --wait
python manage.py migrate
python -m pytest
```

The development settings in `.env.example` match the Compose service. It listens
on `127.0.0.1:55432` on the host. On first startup, PostgreSQL initializes the
persistent volume and creates a separate test role and database.
Use `docker compose down` to stop it while retaining local data.

### Native PostgreSQL

On a local PostgreSQL server, create a development login and database as a
local PostgreSQL administrator. For example, run the following in `psql`:

```sql
CREATE ROLE portfolio_dev LOGIN PASSWORD 'portfolio-dev-only';
CREATE DATABASE portfolio_dev OWNER portfolio_dev;
```

Connect as the local administrator to `postgres` and run
`\i docker/postgres/init-test.sql` in `psql` from the repository root to
provision the separate test role and database. Provision them once per
instance. In `.env`, set the development `DATABASE_*` values for your native
installation, typically with `DATABASE_PORT=5432`. Then run
`python manage.py migrate`.

Set the test port in the shell before running pytest. Use the actual port
if it differs from 5432:

```bash
TEST_DATABASE_PORT=5432 python -m pytest
```

```powershell
$env:TEST_DATABASE_PORT = "5432"
python -m pytest
```

### Test isolation

Both pytest and `python manage.py test` require `portfolio_project.settings.test`. Local and CI runners use a disposable
PostgreSQL instance with the test role and database from the SQL script.
Django uses the role's `CREATEDB` privilege to create and drop
`test_portfolio_test`. Reserve those names for this workflow.

The test settings accept `TEST_DATABASE_HOST` (`127.0.0.1` or `::1`) and
`TEST_DATABASE_PORT` from the process environment. They default to
`127.0.0.1:55432` and fail at startup on invalid values or inherited
`PG*` variables, which libpq can use to redirect connections. Clear those
variables from the test shell. Tests keep media in a temporary directory,
send email to Django's in-memory outbox, and disable external reCAPTCHA
verification. Tests that exercise reCAPTCHA responses use mocks.

### Coverage and lint

With the project's pinned Python version and the PostgreSQL 16 test role and
database set up as above, run these commands from the repository root in an
activated virtual environment:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest --cov --cov-report=term-missing
python manage.py check --settings=portfolio_project.settings.test
python manage.py makemigrations --check --dry-run --settings=portfolio_project.settings.test
ruff check
```

The report shows line and branch coverage for first-party application and project
modules, excluding test code and migrations. Coverage is informational.
Ruff checks syntax, invalid Python constructs, and undefined names.
The isolated suite exercises profile uploads with local storage. Live Backblaze
B2 verification is a separate activity.

### GitHub Actions

The `checks` workflow runs `django-postgres`, `static-build`, and `lint-and-docs`
on pull requests into `master` and pushes to `master`. The `pr-format` job runs
only on pull requests into `master`. It checks that the single standalone
`Closes #N` line points to an open task with the same task ID. Mention related
issues by number without additional closing keywords.

Run the workflow regression cases and the documentation check locally from
the repository root.

```sh
python -m unittest discover -s scripts/ci -p '*_tests.py' -v
python -m scripts.ci.check_docs
```

The documentation check scans prose in this README, the deployment checklist,
and Markdown under `docs/` for unfilled tokens such as `{{PROJECT_NAME}}`. Keep
template syntax and placeholder examples in Markdown code spans or blocks.
See [clean static asset build](docs/static-build.md) for the static and
production settings checks.

## Usage

This portfolio website will automatically display your projects in a grid layout, showcasing each project with basic descriptions. You can add or modify your projects through Django’s admin panel after setting up the database.

To add a new project, log into the admin panel at `http://127.0.0.1:8000/admin/` and add the project details.
