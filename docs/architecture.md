# Architecture

The portfolio is a server-rendered Django application. See [local setup and
verification](../readme.md#installation) for the development workflow and
[the release checklist](../deployment_checklist.md) for the Render boundary.

## Requests and content

See [public editorial ownership](editorial-ownership.md) for admin fields,
permissions, and the visual refresh checklist.

- [Project URL routing](../portfolio_project/urls.py) delegates the portfolio
  pages to [home](../home/urls.py), exposes Django admin, and mounts the JSON
  parser and compression demos as separate apps.
- [Home views](../home/views.py) query `Profile` and `Project` through the ORM.
  The homepage shows featured projects, while the project index and slug-based
  detail route display the project catalog. Django admin manages the stored
  content. PostgreSQL 16 holds relational data and Django migrations define
  schema changes.
- The homepage and standalone Contact page share a form. Native submissions
  render a full page on validation or delivery failure and redirect to Contact
  with a confirmation after sending. HTMX submissions swap only responses
  marked with the contact fragment header. Both use server-side validation,
  reCAPTCHA and the configured mail backend.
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
  and `SiteContent.get_content()` once per request on the homepage, Contact page,
  project index and detail pages, and both demo pages. A missing singleton returns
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
  The Contact page and both demos inherit the shared description and keep their
  own titles.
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

The mutation service validates permission, the proposed change and obvious limits
before staging. It stages new bytes before taking the mutation lock or entering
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

### Public AI Workflows page

The public `/ai-workflows/` view loads the existing shared profile and site
content, the visible current blocks in model order, and the page state's
content update timestamp. The last two queries are independent of block count.
It does not load revision payloads or check image availability. Images use
validated Workflow upload keys and the Workflow storage URL builder.

The Workflow Overview is extracted from the same visible-block query and
rendered at the start of the detailed page. The homepage selects only the
Overview text in one visibility-filtered query. A PostgreSQL partial unique
index permits a single Overview row across both visibility states.

Heading blocks provide H2/H3 navigation with stable UUID-based anchors.
Markdown blocks and paired image companions use their respective scoped
renderers. The public page uses responsive standard, wide and paired figures.
The SiteContent singleton holds independent optional AI Workflows SEO overrides;
restoring blocks leaves those fields untouched. The initial page has no update
timestamp, and checkpoints and SEO edits do not change the content timestamp.

### Workflow page history and recovery

`home.workflow_mutations` is the write boundary for the shared Workflow page.
Every write takes an expected revision number and runs in autocommit mode.
Active staff need Workflow block add permission for `add_block` and change
permission for `change_block` and `reorder_blocks`. Position assignments
cover hidden as well as visible blocks. The service rechecks permissions
before staging an upload and again under the mutation lock. Revision records
identify the editor who performed the change. Authorized editors can read
the current revision token without access to history.

Django admin calls the service outside the default admin transaction. View
permission lets staff inspect blocks. Delete, the history list and detail,
checkpoints, restore, and undo require an active superuser with staff access.
The history list shows 25 revisions per page and bounds its count and rows
to the revision current when the request began. Only selected snapshots are
decoded for display. Recovery models have no default permissions or editable
admin registrations. `create_checkpoint` adds a trimmed, case-sensitive,
unique UTF-8 name to the current revision.

See [Restricted Workflow editor](workflow-editor.md) for owner provisioning,
credential handoff, effective grants and revocation. Model admin change,
delete, history and password-change views check model permissions before
looking up protected objects. The admin public-URL shortcut also checks model
and object authority before redirecting.

Admins use the numeric position to order blocks and the visibility checkbox
to hide them. New blocks can append by leaving position blank. Saving applies
the changes immediately. After a stale submission, open the latest form and
reconcile the retained text with the saved values before submitting again.
Browsers require the file to be selected again after a rejected upload.

Migration 0023 requires an empty WorkflowBlock table, including hidden blocks.
It holds a PostgreSQL table lock through commit while checking the precondition
and seeding empty revision 0 and its singleton state. A populated table aborts
the migration and rolls back the new recovery tables while preserving the live
rows and their stored media. Keep Workflow writes paused, preserve the data,
and obtain a separately reviewed recovery decision before retrying.
A first write after a database flush can initialize both rows together. PostgreSQL
serializes writes on the singleton with a three-second acquisition deadline.
Under that lock the service checks the expected revision and compares the
live page with the latest snapshot. Version 1 is ordered JSON containing
every Workflow block, including hidden blocks, original UUIDs, UTC creation
timestamps, positions, content fields and media keys. Pages containing an
Overview use version 2 and include its introduction and all three heading and
description pairs on that row alongside the existing visibility field. Pages
without an Overview continue to use version 1 so existing snapshots and
digests retain their original format. Restore and undo accept both versions.
The service hashes the
canonical UTF-8 bytes with SHA-256. A changed page, its post-change snapshot
and the state pointer commit together. No-op edits leave the pointer and
content timestamp unchanged. Checkpoints share the existing payload and
leave both values unchanged. Revision and checkpoint metadata capture the
actor's username even if the account is later removed.

The service counts hidden blocks, paired-image companion Markdown and all
retained media keys. The ceilings are 100 blocks, 20 images, 100 KiB per
Markdown value, 256 KiB Markdown across the page, 200 retained revisions
including revision 0, 100 distinct retained image keys and 100 checkpoint
names of up to 100 characters. Restricted editors share ceilings of 160
retained revisions including revision 0 and 80 distinct retained image keys
across live and historical content. At the editor revision ceiling or above,
no-op edits can still succeed. At the editor image key ceiling or above,
edits that keep the retained key count steady can still succeed within the
other limits. The service uses fresh actor authority and checks both
reservations before staging an upload and again under the mutation lock.

The owner can use the remaining capacity up to 200 revisions and 100 image
keys. This reserve is finite. Write results report usage at 80% of the
applicable limits. An explicit owner restore can append a revision beyond
the owner's revision ceiling. Ordinary content changes that would append a
revision remain blocked at that ceiling. The service retains history and
historical media.

`restore_revision` validates the target and checks each distinct referenced
object with a lightweight probe before opening the transaction. The sequential
probe batch has one 15-second deadline. S3 uses one HEAD attempt per key, with
connection and read timeouts sized to the remaining budget. A timed-out call
can finish its in-flight read in a bounded worker pool. The restore fails and
starts no further probes after the deadline. The service rechecks the target
and expected revision under the lock before applying the page. A restore
recreates deleted blocks with their original anchors and creation timestamps,
removes subsequent additions and appends a snapshot. To undo, restore the
revision that was current immediately before the restore. A restore can move
away from a page with missing media. Undo in that case requires recovering
the missing images first.

Direct ORM, SQL or database-tool edits bypass the service. Canonical drift
blocks ordinary mutations, checkpoints and restore while preserving the live
rows and history for investigation. The digest checks consistency. A writer
with direct database access can rewrite both data and hashes, and the service
cannot detect transient changes that leave no drift. Direct inserts can also
bypass the singleton lock. For an incident, pause
editorial writes, capture the live rows and retained history, and investigate
the database and storage before making a separately reviewed recovery decision.
Before reversing migration 0023, pause Workflow writes and secure a database
backup with a verified restore. Reversal drops history, checkpoint metadata
and the singleton while preserving live blocks and stored objects. Reapplying
0023 to a table with surviving blocks aborts under the same empty-table
precondition. Preserve those blocks and the backup until the owner has a
separately reviewed plan to recover a consistent set of live rows and history.

Use `python manage.py list_orphaned_workflow_uploads` with the intended
database and Workflow storage to report candidate keys from
`workflow_images/uploads/`. The report checks current and hidden rows and
every retained snapshot before emitting candidates. If a history payload or
listing cannot be validated, it emits no candidates. Pause and drain editorial
writes and independently verify each exact key against live and historical
references before any separately approved cleanup. A report can become stale
or include an in-flight upload. Known public media URLs can persist after a
block is hidden or deleted from the page.

The public Workflow view reads only visible live blocks and the current content
update timestamp. It renders user Markdown through the scoped safe renderer
and creates image URLs locally after validating their keys. URL generation
failure renders the figure fallback and logs only the exception type. Public
requests do not probe storage, traverse history or change database state.
The page's SEO fields are owner-managed in SiteContent. Migration 0024 adds
optional, blank-default title and description columns without rewriting
existing editorial data. Apply migrations before starting the new code.
Code-only rollback to a compatible earlier release can retain those columns
and the 0023 history tables. Reversing 0024 discards Workflow SEO values, and
reversing 0023 discards recovery history. While older code is active, pause
Workflow writes and deactivate retired actors instead of deleting them.

See the [authoring, recovery and audit guide](workflow-editor.md) for publication,
capacity escalation, owner recovery, media limitations and account retirement.
The [release checklist](../deployment_checklist.md) records the separately
owner-authorized release gates.
