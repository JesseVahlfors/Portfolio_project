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
  configured build, migration and start commands in Render.
- **Reproducible Render build and runtime pinning:**
  - Align the Render build command to install Python dependencies and build
    Tailwind from the audited lockfile rather than `manage.py tailwind install`:
    `pip3 install -r requirements.txt && npm ci --include=dev --prefix theme/static_src && npm run build --prefix theme/static_src && python manage.py collectstatic --noinput`
  - Keep the pre-deploy command `python manage.py migrate` and start command
    `gunicorn portfolio_project.wsgi:application`.
  - Render's descending runtime precedence is `PYTHON_VERSION` >
    `.python-version` (`3.13.18`) for Python, and `NODE_VERSION` >
    `.node-version` > `.nvmrc` (`24.24.0`) > `package.json` `engines.node` for
    Node.js. Explicit `PYTHON_VERSION` / `NODE_VERSION` env vars are optional
    when `.python-version` and `.nvmrc` are present (with no `.node-version`
    override), or may be set explicitly to `3.13.18` and `24.24.0` to pin with
    highest precedence. Confirm the actual Python, Node.js, and PostgreSQL 16
    versions in the new release logs.
- **Database backup and legacy env cleanup (release-only):**
  - Confirm a fresh `pg_dump` backup and verified local restore (`M1-T07`) plus
    the local media backup exist outside the repository before releasing. If
    the release changes the schema or data, confirm the backup and recovery
    plan with Jesse.
  - Legacy Render environment variable retirement candidates (unreferenced in
    current code and git history; retire only during an authorized release):
    `DEFAULT_FROM_EMAIL1` and `B2_TEST_BUCKET_NAME`. (`DEBUG` on Render is
    ignored because `prod.py` hardcodes `DEBUG = False`; keep
    `AWS_REQUEST_CHECKSUM_CALCULATION` and `AWS_RESPONSE_CHECKSUM_VALIDATION`,
    which `prod.py` reads.)
- **Workflow history migration and rollback (0023):**
  - Before applying 0023 during an authorized release, confirm the verified
    database and media backups and pause and drain all Workflow writers.
    Confirm with a read-only check that `home_workflowblock` is empty,
    including hidden rows. The migration enforces this check before seeding
    empty revision 0.
  - If any blocks exist, stop the release and preserve the rows, media and
    backups. Obtain a separately reviewed recovery decision from Jesse
    before retrying. Migration 0023 rolls back its schema changes on
    rejection and leaves the existing rows intact.
  - Before reversing 0023, pause Workflow writes and verify a restorable
    backup that includes recovery history. Schema reversal removes revisions,
    checkpoints and the state pointer while preserving live blocks and
    media. Reapplying 0023 with those blocks still present aborts. Preserve
    the surviving content and recover a consistent database state through
    the separately reviewed plan before retrying.
- **Trusted proxy boundary gate and staged HSTS:**
  - Verify the HTTPS scheme Django will receive before releasing behind Render.
    [Render terminates TLS at its edge](https://render.com/docs/web-services#connecting-from-the-public-internet)
    and forwards HTTP to the app. A successful public redirect does not
    establish how the service receives `X-Forwarded-Proto`. Confirm that every
    path to Gunicorn, including the custom domain via Cloudflare, the Render
    hostname and any private ingress, prevents untrusted clients from supplying
    that header as received by Django. The trusted ingress must replace client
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
    scheme and HSTS plan with Jesse before releasing if the boundary is
    unresolved.
  - Start HSTS with `SECURE_HSTS_SECONDS=3600`. Keep
    `SECURE_HSTS_INCLUDE_SUBDOMAINS` and `SECURE_HSTS_PRELOAD` off during this
    stage. `CSRF_TRUSTED_ORIGINS` defaults to the canonical HTTPS origin.
    Configure legitimate additional origins explicitly if needed.
- **Least-privilege B2 key cutover and post-revocation rollback implications:**
  - Before the live release, verify `Profile` upload, safe replacement,
    readback, and cleanup against the isolated test bucket using
    `python -m scripts.verify_b2_storage --confirm-isolated-b2-test` with
    dedicated `B2_ISOLATED_TEST_*` credentials and `B2_FORBIDDEN_BUCKETS`
    naming an existing isolated control bucket in the same region. The test
    key must be active, scoped to the isolated test bucket and compatible with
    the test prefix. Native authorization must confirm bucket scope, required
    data capabilities and absence of forbidden administrative capabilities.
    Record the credential-isolation and Profile success lines as evidence for
    this cutover prerequisite. The command above runs the Profile checks only.
    If a separately authorized combined run later fails its Workflow checks,
    its completed isolation and Profile results still apply to this prerequisite.
  - During the authorized release, swap Render's `B2_APPLICATION_KEY_ID` and
    `B2_APPLICATION_KEY` to the new least-privilege production key scoped only
    to the production media bucket. Keep the previous overprivileged
    production B2 key active until all live media and smoke checks pass.
  - Revoke the superseded overprivileged production key in Backblaze B2 **only
    after** live checks (including existing image rendering and a safe
    copy-only `Profile` check) succeed.
  - **Post-revocation rollback warning:** Revoking the superseded production
    key is a one-way credential cutover. Rolling back code or environment
    snapshots that still reference the revoked key will break media reads,
    uploads, and deletes unless the new least-privilege production B2 key (or a
    newly provisioned replacement key) remains configured in Render.
- **Workflow image storage release gate (M3-T07):** Obtain separate owner
  authorization for live verification on disposable B2 resources, outside CI
  and without production credentials or services. Provision disposable local
  PostgreSQL using the test role in `docker/postgres/init-test.sql`. Set the
  `B2_ISOLATED_TEST_*` variables for an active key restricted to the isolated
  bucket and configured prefix under `media/`. Set `B2_FORBIDDEN_BUCKETS` to an
  existing isolated control bucket in the same region. Review the target,
  permissions and prefix, then invoke
  `python -m scripts.verify_b2_storage --confirm-isolated-b2-test --verify-workflow`.
  Both `HeadBucket` and `ListObjectsV2` must confirm authorization denial on
  that control bucket before the verifier stages any data. Each run uses a
  fresh subprefix. Verify Workflow full-resolution readback, replacement with
  retention of the old key, restore and undo through the service's bounded
  `HeadObject` probes, absence for a known missing key, and absence after
  cleanup of the run's tracked Workflow test objects.
  Missing buckets, malformed requests, region redirects or mismatches, and
  transient or unexpected errors leave the gate incomplete. A cross-region
  response requires a correctly configured same-region control and a rerun.
  Complete the T07 gate only when this invocation exits successfully and
  reports `Verified Workflow` with its isolated run prefix. A Profile-only
  success or a combined run that exits with a Workflow error leaves the
  Workflow release gate incomplete,
  even if it already reported successful isolation and Profile checks.
  Record non-secret results in the private release record.
- **Manual release and live smoke checks:**
  - Trigger the manual release only after explicit owner authorization. Check
    the release logs for pinned Python/Node versions, lockfile-based Tailwind
    build, `collectstatic`, and `migrate`.
  - Verify public pages (`/`, `/projects/`, `/projects/JSON-Parser/`,
    `/projects/jv-compression-tool/`, `/robots.txt`, `/sitemap.xml`), uploaded
    CSS and B2 images, demos, and Django admin.
  - Verify HTTP and apex redirects reach the canonical HTTPS site without
    looping, the expected HSTS header is `max-age=3600` (without
    `includeSubDomains` or `preload`), CSRF and session cookies carry `Secure`,
    and `/__debug__/` and `/__reload__/` return 404 on HTTPS.
  - Verify the contact form, admin login, and a safe copy-only `Profile` check
    on the canonical HTTPS hostname.
  - Record the released SHA, runtime versions, smoke-check results, key
    revocation confirmation, and rollback note in the private release record.
- **Controlled Markdown cutover and M2 editorial release (when releasing M2-T01+):**
  - **Public email publication gate:** Before releasing M2-T03+, Jesse must
    verify that the stored `Profile.email` value is intended for public display
    on the homepage (rendered as a `mailto:` link). Contact form delivery
    remains separate via `DEFAULT_FROM_EMAIL` and `CONTACT_TO_EMAIL`.
  - Freeze editorial edits to `Profile`, `SiteContent`, and `Project` for the
    cutover window.
  - Take the normal fresh `pg_dump` backup plus a fresh private exact export of
    `Profile.bio` and `Project.detail_description`. Confirm the reviewed
    conversion plan still matches current record IDs and original SHA-256
    hashes (re-audit and review before proceeding if any record changed).
  - Deploy the safe Markdown-rendering release (`manage.py migrate` applies
    additive migrations `0019` and `0020`, seeding `SiteContent` `id=1`, and
    `0021`, which changes only Project.link field metadata without rewriting
    stored links or changing its 200-character nullable column) and
    confirm previous HTML-rendering instances have drained before writing
    Markdown to the database. A brief window of escaped legacy HTML under the
    new renderer is acceptable; never serve raw Markdown through old `|safe`
    templates as a deliberate intermediate step.
  - Run `python manage.py convert_html_to_markdown --apply --plan <private-plan> --backup <private-backup>`
    (retaining the private originals backup outside the repository), then
    smoke-check `/`, `/projects/`, every `/projects/<slug>/` page,
    `<title>` and `<meta name="description">`, `SiteContent` defaults,
    `Profile.email` display, and admin Markdown preview. Check that the existing
    `/JSON_parser/` and `/compression_demo/` links still work and the Project
    admin can validate them unchanged when saving Markdown/SEO edits. Perform
    edit/save verification on synthetic records before release; do not make
    arbitrary live content changes. See [Project demo links](docs/markdown.md#project-demo-links)
    for the supported formats.
  - **Recovery / rollback:** If conversion fails or rollback is required, keep
    editorial edits paused and restore exact original HTML descriptions via
    `python manage.py convert_html_to_markdown --rollback --backup <private-backup>`
    (which refuses mismatches without overwriting post-cutover edits) or from
    the fresh `pg_dump` backup **before** returning to the prior HTML-rendering
    release, keeping active least-privilege B2 credentials intact. Distinguish
    description restoration from **schema reversal**: reversing `home`
    migrations back to `0018` drops `home_sitecontent` and removes
    `Profile.professional_role`, `Profile.hero_headline`, `Project.seo_title`,
    and `Project.seo_description`, permanently discarding any values stored in
    those new editorial fields. See [docs/markdown.md](docs/markdown.md) and
    [docs/architecture.md](docs/architecture.md).

## M3 release and rollback gates

M3-T07 prepares the software and verification procedure for review. The owner
must separately authorize and record each operational gate in the private
release record before reliance or release.

- Verify the reviewed master SHA, all required checks and independent review.
  Reconcile the milestone exit criteria and retrospective. Evaluate Neon and
  CodeRabbit against actual reviewed heads, valid unique findings, missed
  defects, review cost and latency. Keep the remaining review configuration
  unchanged. Triage findings #91–#95 and #98 separately.
- M3-T02 and #56 are resolved by [PR #84](https://github.com/JesseVahlfors/Portfolio_project/pull/84).
  The M3-T03 verifier extension was integrated by [PR #86](https://github.com/JesseVahlfors/Portfolio_project/pull/86).
  Confirm their reviewed evidence before relying on the combined verifier.
  The combined isolated B2 command in the checklist must exit 0 and report
  `Verified Workflow`, with native credential scope isolation and the expected
  workflow prefix. Inspect positive and missing-key HEAD/read outcomes,
  authorization denial, timeout and unexpected failure handling before relying
  on restore. Offline stub and disposable local tests cover these error paths;
  the live isolated run is a separate owner-operated gate. Treat storage
  errors or permission denial as failures, never as evidence of absence.
- Separately authorize verification of the production B2 key scope and confirm
  the exact media bucket, required prefix access, read/upload/HEAD capabilities
  and absence of unauthorized privilege expansion. Keep credentials private.
  Record evidence of scope without logging secret values.
- Freeze and drain editorial writers, take fresh database and media backups,
  including retained historical keys, and verify a local restore of matching
  database and media. Confirm migration 0023's empty-table precondition and
  apply migrations before starting the new code. Migration 0024 adds two
  optional SEO columns with empty defaults to SiteContent; existing rows
  remain valid. Record the migration and rollback decision before release.
- Confirm owner-approved initial public content or an explicitly approved empty
  page. Review diagrams, alt text, SEO, public links and public contact details.
  Real editor provisioning or credential handoff is a separate owner decision.
- Keep auto-deploy disabled. Obtain explicit owner authorization for the manual
  release and subsequent production smoke checks. Include AI Workflows desktop
  and mobile navigation, rendered content and images, metadata, sitemap,
  existing portfolio pages, demos, contact, and admin login and access controls.
- For rollback, pause writers and prefer a compatible code-only release while
  retaining the additive columns, history and media. Deactivate retired actor
  accounts while using code without history-aware deletion. Destructive schema
  reversal requires separate authorization and a reviewed recovery plan:
  reversing 0024 loses Workflow SEO values; reversing 0023 loses checkpoints,
  revisions and the state pointer and prevents reapplying 0023 while live blocks
  remain. Do not remove historical media or rely on schema reversal as content
  recovery. Restore a consistent database/media backup if required and retain
  the active least-privilege storage credentials.

Live isolated B2 verification, production key scope, backup and restore
readiness, initial content approval, provisioning, manual deployment and
post-deploy checks are outstanding until separately recorded by the owner.
Final visual design and the optional isolated agent experiment are separate
from software acceptance. See the [editor guide](docs/workflow-editor.md).

### Workflow Overview rollout and recovery

- Apply `home.0026_workflow_overview` after `home.0025_project_proof` in the same
  release as the application code. The migration leaves the overview empty.
  Verify that the homepage AI Workflows section shows its heading and link,
  and that existing AI Workflows blocks and section links still render.
- After the owner approves the copy, the existing Workflow editor can save one
  overview for the homepage teaser. Hidden overviews occupy the same singleton
  slot. After deploying the homepage-only placement correction, verify the
  saved teaser on the homepage and the detailed introduction, blocks and section
  links on AI Workflows. Verify the heading-and-link fallback and the detailed
  empty state with synthetic data before deploying the correction.
- Before any overview save, the previous release can run against the additive
  schema with writers paused during the switch. Keep the migration applied.
  A saved overview, even if hidden, introduces a version 2 history entry. From
  that point, use a release that supports both snapshot versions for code
  rollback. For content rollback, hide the overview or review and restore a
  complete page revision in Workflow history. Undo can recover the preceding
  state. Preserve the revision history, checkpoints and all referenced media.

## Homepage proof and project diagrams

Migration `home.0025_project_proof` assigns the existing Job Application Tracker
when present and records the two published static diagrams in its new slots.
Standard static collection publishes those files. The migration does not copy
files to media storage. Apply this migration before the separate Workflow
Overview change (M8-T05), which should depend on this migration when it lands.

After the owner authorizes a deploy, verify the homepage case-study link, both
proof figures, the tracker detail, and the lead featured card. In Django admin,
edit the two ordered slots under Project and choose or clear the proof project
under Site Content. A selected project with a reachable detail page keeps the
case-study CTA if its images are unavailable. With an empty or deleted selection,
the featured-work CTA is used.

Migration `home.0027_project_diagram_variants` adds optional mobile files and
stored geometry for both variants in each slot. Apply it before running the
updated application. Its database defaults support inserts from the previous
release. Existing paths are retained and older uploads may have no geometry.

PostgreSQL requires a desktop file whenever its slot has a mobile file. If an
application rollback leaves migration 0027 applied, clear the affected mobile
reference in the current admin before using the previous release to clear its
desktop reference. Back up the database before reversing 0027, which drops the
mobile references and stored geometry while retaining the media objects.

Each mobile variant needs a desktop diagram, label, and alt text in the same
slot. Upload a single-frame JPEG, PNG, or WebP up to 5 MiB and 4096 pixels per
side, or a supported static UTF-8 SVG up to 256 KiB. For SVG upload copies, move
class styles to supported presentation attributes and remove the stylesheet and
class attributes. Marker and filter references can point to definitions in the
same SVG.

Replacing or clearing an uploaded diagram retains its old file, including across
a transaction rollback. `python manage.py list_orphaned_project_diagram_uploads`
reports unreferenced uploads for operator review. Recheck references and backups
before removing any object. Both desktop and mobile references protect files
from this inventory. The bundled diagrams are managed through static files.
