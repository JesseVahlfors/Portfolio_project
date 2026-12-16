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
- Long-form editorial fields (`Profile.bio` and `Project.detail_description`)
  store raw Markdown in the existing `TextField` columns and render through the
  shared [`home/markdown.py`](../home/markdown.py) pipeline (`markdown-it-py`
  with raw HTML disabled + `nh3` allowlist sanitization, 100 KiB UTF-8 limit).
  Django admin preview uses the same server-side rendering path with CSRF,
  permission, and request-size checks. See [Markdown authoring and
  conversion](markdown.md).
- Plain-text editorial copy and SEO metadata live on `Profile`
  (`professional_role`, `hero_headline`), `Project` (`seo_title`,
  `seo_description`), and the typed singleton `SiteContent` (`id=1` enforced by a
  database check constraint and seeded deterministically by migration `0020`).
  Outer whitespace is stripped on validation and save; whitespace-only optional
  fields normalize to empty strings. Django admin groups these fields and
  disallows adding, deleting, or bulk-deleting `SiteContent` without creating
  rows on `GET`.
- [`PublicContentMixin`](../home/public_context.py) loads the first `Profile`
  and `SiteContent.get_content()` once per request on the homepage, project
  index and detail pages, and both demo pages. A missing singleton returns
  unsaved defaults, and blank section copy falls back to the same defaults.
  Admin, contact and demo fragments, the parser API, robots and sitemap do not
  use this mixin. Homepage skills and the shared shell reuse the loaded profile.
  A blank hero headline falls back to a name-based greeting, or to a neutral
  greeting when no name is available. Blank public links are omitted. Before
  release, the owner must verify `Profile.email` is intended for publication.
  The contact form uses the delivery settings independently of `Profile.email`.
- The homepage, project index, and project detail accept full SEO title and
  description overrides. At render time, values are whitespace-normalized and
  autoescaped. Blank or overlong values use the same fallbacks as unset values.
  The homepage and index fall back to `Home` and `Projects` for their titles,
  and to the shared default description, then the legacy description.
  Both demos inherit the shared description and keep their own titles.
  Project details fall back to the project title, profile name when available,
  and professional role (`Software Developer` by default). Their description
  falls back to plain text extracted from sanitized Markdown, then to the
  project title. Extraction preserves block boundaries and inline continuity.
  Generated descriptions longer than 160 characters end with an ellipsis
  within that limit.
- **Reverse migration implications**: reversing `home` migrations back to
  `0018` drops `home_sitecontent` and removes `Profile.professional_role`,
  `Profile.hero_headline`, `Project.seo_title`, and `Project.seo_description`,
  discarding all values stored in those new editorial fields while leaving all
  pre-existing `0018` columns and records intact.

## Public demo limits

The compression demo accepts up to 400 KiB of base64 input and emits up to
1 MiB of decompressed bytes. The pinned jv-compression-tool decoder buffers
the whole result and has no output limit. The demo reuses its JV header
reader and Huffman tree builder, checks the output budget before each
decoded byte, and rejects incomplete streams or mismatched symbol counts.
The compression form keeps its 250 KiB text limit.

The JSON demo accepts up to 512 KiB of pasted UTF-8 text or a 512 KiB UTF-8
`.json` upload (case-insensitive). File size is checked before reading the
uploaded file into the parser. Django processes the multipart request
before this check. The parser accepts up to 20 nested containers, counting
the root container as level one. Input errors return HTTP 400 with a
fixed message.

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

## Image uploads

New Profile and Project image uploads accept JPEG, PNG and WebP up to 5 MiB
and 4096 × 4096 pixels. For ORM writes, assign an uploaded file to the image
field and save the model. The admin validates uploads on the image field.
Existing image references require no storage access on copy edits.

The Profile save writes a thumbnail at a fresh storage key and saves the name
returned by storage. Superseded files are removed after the database commits,
if neither model references them. Delete errors are logged with the object key.
Profile image changes do not require a database migration or backfill.

File storage is outside the database transaction. A database write error
during the Profile save triggers an attempt to delete the newly written key.
A later rollback or commit failure, a process interruption, or a storage write
that fails after creating an object can leave an unreferenced upload. The prior
image stays available after a rollback. Refresh the model instance before
retrying after an outer rollback because Django does not restore model fields.

Use `python manage.py list_orphaned_profile_uploads` with the intended database
and media storage to list unreferenced objects under `profile_images/uploads/`.
It only reports keys. Before removing any reported object or retrying a failed
deletion from the logs, pause and drain image writes, then confirm that neither
Profile nor Project references the exact key. This avoids mistaking an in-flight
upload for an orphan. Legacy objects outside that prefix are excluded from the
report.

### Workflow image staging

`home.workflow_images.stage_workflow_image` accepts a Django upload and checks
the decoded format. It accepts a single PNG, JPEG, or WebP frame up to 5 MiB
and 4096 × 4096 pixels. It applies orientation at full resolution and encodes
fresh pixels, preserving transparency and discarding identifying metadata.
It uses optimized PNG, strict lossless WebP, or RGB JPEG at quality 90 in
the input format. The buffer rejects output over 5 MiB with export guidance.
Pillow's WebP encoder assembles one encoded frame in memory before writing it
to the buffer, so the input pixel limit also bounds native encoding work.

The service writes to a fresh UUID-based key under `workflow_images/uploads/`.
It validates the actual name returned by storage against the model field and
the new upload's UUID, including a storage collision suffix if present. The
production Workflow storage alias shares the media location and sets finite
connection and read timeouts, a single request attempt, and collision checks.
Each object fits in a single upload request. Local development and tests can
use the configured default filesystem storage.

T03 callers validate permission, the proposed mutation and obvious limits
before staging. Stage new bytes before taking the mutation lock or entering
the outer database transaction. Under the lock, recheck permission, limits and
the mutation's preconditions. Use the staged result's `key` as the new reference.
Copy edits, visibility changes and block deletion need no storage probes or
deletions for existing keys. Old keys remain available for history and restoration.
Editor payloads supply uploads. The service supplies storage references.

After a definite failure, once the caller can rule out every live or historical
reference to the staged object, call `discard_after_failure()` outside the
transaction. It deletes only that new object and reports cleanup failure with
`False` and a log containing the key. If the commit or reference status is
uncertain, call `retain_if_uncertain()` to report the retained key for later
reconciliation. A failed storage write or an invalid storage response logs
the candidate key and leaves any possible object untouched. Before removing
a reported candidate, pause and drain writes and verify the exact object and
its references against live blocks and retained history.
