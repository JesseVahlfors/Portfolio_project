# Markdown Authoring, Sanitization, and Conversion

`Profile.bio` and `Project.detail_description` store raw Markdown in the existing
`TextField` columns (no format-flag columns and no dual-format renderer). Short
editorial fields remain plain text.

## Rendering and sanitization boundary

All public rendering and Django admin preview pass through the single shared
pipeline in [`home/markdown.py`](../home/markdown.py):

1. **Size limit**: Every Markdown value is limited to **100 KiB (`102,400` UTF-8
   bytes)** across admin form validation, admin preview, rendering, and
   conversion output. Oversized form/preview inputs are rejected with a clear
   validation error. If an oversized value is already stored in the database,
   public pages render a safe generic fallback notice instead of exposing raw
   content or failing the request.
2. **Parser**: `markdown-it-py==4.3.0` runs in strict CommonMark mode with
   `html=False` (raw HTML blocks and inline tags are escaped as literal text),
   `linkify=False`, `typographer=False`, `breaks=False`, and `maxNesting=20`,
   with built-in GFM `table` and `strikethrough` enabled. Any `#` (`h1`) heading
   tokens are mapped to `<h2>` before rendering so page templates own `<h1>`.
3. **Sanitizer**: `nh3==0.3.8` (Rust `ammonia 4.2.5`) enforces an explicit HTML
   allowlist, strips HTML comments and active tags (`script`, `style`, `iframe`,
   `object`, `embed`, `svg`, `math`), strips inline CSS (`style`), event
   handlers, `id`, and arbitrary classes, adds `rel="noopener noreferrer"` on
   links, and sets `loading="lazy"` on images. The shared renderer marks sanitized
   `nh3` output safe via `mark_safe()`. Raw fields are never output with `|safe`.

### Supported Markdown contract

- **Structure**: headings `##`–`######` (`#` renders as `<h2>`; prefer `###` or
  deeper inside `bio` and `detail_description`), paragraphs, hard line breaks
  (`\` or two trailing spaces), horizontal rules (`---`), and blockquotes (`>`).
- **Inline formatting**: `**bold**`, `*italic*`, `~~strikethrough~~`, and inline
  `` `code` ``. Underline (`<u>`) is not supported; raw HTML is never executed.
- **Lists**: unordered (`-`) and ordered (`1.`, with positive numeric `start`),
  including nested lists.
- **Code blocks**: fenced or indented code blocks. Optional language info
  strings on fenced blocks emit `class="language-..."` on `<code>` only when
  matching `^language-[a-z0-9][a-z0-9_+-]{0,30}$` (lowercased).
- **Tables**: GFM pipe tables (`table`, `thead`, `tbody`, `tr`, `th`, `td`).
  Inline alignment `style` attributes are stripped.
- **Links (`<a href>`)**: `https://`, `http://`, `mailto:`, safe root-relative
  `/path`, and same-page `#fragment`. Protocol-relative (`//...`), backslash
  (`/\\...`, `/%5C...`), control-character, obfuscated, and `javascript:` /
  `vbscript:` / `data:` / `file:` URLs are rejected. `target` is not allowed.
- **Images (`<img src>`)**: `https://` and safe root-relative `/path` only
  (`http://`, `mailto:`, `#fragment`, `data:`, `javascript:`, protocol-relative,
  and backslash forms are rejected).

## Project detail contents

Project detail pages derive their contents links from the sanitized H2 through
H6 headings. The page adds generated `project-section-<slug>` IDs and focus
targets after sanitization. Headings with no text or image alt text are skipped.
Headings whose text cannot form a slug use `heading`. Repeated slugs get a
`--2`, `--3`, and so on suffix in document order. Links are stable across
renders of the same headings. Renaming a heading or reordering headings that
share a slug can change which fragment identifies it.

## Project demo links

The optional Project admin `link` field accepts complete HTTP/HTTPS URLs or
safe root-relative paths, such as `/JSON_parser/` and `/compression_demo/`
(up to 200 characters). Leave it empty for no demo link. Enter the complete
value; the editor does not infer a scheme or strip surrounding whitespace.
Protocol-relative URLs, unsafe schemes, malformed percent escapes, invalid
absolute hosts/ports, control characters, and literal or encoded backslashes
are rejected. This field is separate from Markdown links and from GitHub,
PyPI and Profile URL fields, whose validation is unchanged.

## Django admin preview

`ProfileAdmin` and `ProjectAdmin` share `MarkdownPreviewAdminMixin` in
[`home/admin_markdown.py`](../home/admin_markdown.py):

- **Server-side parity**: Preview posts to an admin-scoped endpoint backed by
  `home.markdown.render_markdown()` (no client-side Markdown parser).
- **Security and bounds**: Enforces `POST`, Django CSRF, active staff status,
  model add permission on add pages, and model-level change permission prior to
  object lookup alongside object-specific change permission on existing records
  (unauthorized staff receive HTTP 403 regardless of whether an object ID
  exists). Request bodies are bounded to **1 MiB** before parsing, and Markdown
  values to **100 KiB UTF-8**. Preview performs zero database writes or storage
  access.
- **Fallback**: Existing records also show a server-rendered preview of the
  saved value without JavaScript.

## Controlled one-time HTML-to-Markdown conversion

Legacy HTML descriptions are converted via
`python manage.py convert_html_to_markdown`, never via an automatic schema
migration:

1. **Audit (read-only)**:
   - Against an isolated database:
     `python manage.py convert_html_to_markdown --audit --output /private/plan.json --report /private/report.md`
   - Against an offline private JSON export containing only record identifiers
     and original long-description values:
     `python manage.py convert_html_to_markdown --audit --input-export /private/export.json --output /private/plan.json --report /private/report.md`
   - Keep actual descriptions, exports, plans, reports, and backups outside the
     repository. Plan JSON, review report Markdown, and pre-conversion backup
     artifacts are written atomically with owner-only (`0o600`) permissions
     where supported by the OS.
   - Every audited record—flagged and unflagged—starts with `"reviewed": false`.
     Review every record and any flags (`legacy_h1`, unsupported tags such as
     `<u>`, dropped attributes, disallowed URLs, malformed HTML, or oversized
     output), then set `"reviewed": true` explicitly on each approved record.
2. **Apply (transactional)**:
   - `python manage.py convert_html_to_markdown --apply --plan /private/plan.json --backup /private/backup.json`
   - Refuses any record without explicit `"reviewed": true` (including
     unflagged records, `"reviewed": false`, missing, or non-boolean values),
     duplicate/missing/extra records, oversized converted Markdown, existing
     backup paths, or intervening edits (original SHA-256 mismatch). Locks
     target rows, writes the recoverable originals backup privately before
     updating, applies field-only `QuerySet.update()` writes (zero model
     `.save()` hooks and zero storage/B2 access), and rechecks the exact record
     set before commit.
3. **Rollback (transactional, fail-closed)**:
   - `python manage.py convert_html_to_markdown --rollback --backup /private/backup.json`
   - Verifies exact record set and confirms every current value matches the
     expected `converted_sha256` before restoring exact originals via
     `QuerySet.update()`. Refuses mismatches without a force-overwrite option so
     post-cutover edits cannot be silently clobbered.

See [deployment_checklist.md](../deployment_checklist.md) for the separately
authorized production cutover and recovery sequence.

## Sanitizer advisory disposition (`#53`)

M2-T01 replaces deprecated `bleach==6.2.0` (and unused `webencodings==0.5.1`)
with `nh3==0.3.8` (bundling Rust `ammonia 4.2.5`) and upgrades
`markdown-it-py` to `4.3.0`. This resolves the Bleach-specific advisories
recorded in issue `#53` (`GHSA-gj48-438w-jh9v`, `GHSA-8rfp-98v4-mmr6`,
`CVE-2026-145194`). Issue `#53` remains open for the six unrelated residual
packages (`requests`, `idna`, `Jinja2`, `djangorestframework_simplejwt`,
`Pygments`, and `pytest`).

## Workflow blocks

Workflow uses one shared collection ordered by `position`, `created_at`, and
UUID. Positions can tie and must be integers from 0 to 1,000,000. Saving a new
block with the position omitted appends at the largest position plus 10, or
at 10 for an empty collection. The largest position includes hidden blocks.
If the next position would exceed the limit, supply an explicit in-range
position. When restoring a block, pass its original UUID and creation time.
Heading anchors use `wf-section-<uuid>` and survive edits and reordering.

Heading text, image alt text, and captions are plain text. Escape them at
the presentation boundary. Image references are relative storage keys under
`workflow_images/uploads/` with a single safe filename. Only the image service
supplies those keys. Model validation checks the reference syntax without
accessing storage. Use the Workflow admin or `home.workflow_mutations` to
change block content and record its revision.

Use the `markdown` mode for ordinary Workflow Markdown and `image_companion`
for a paired image's companion. Both share the 100 KiB UTF-8 limit, reject
parsed image tokens, and escape raw HTML. Ordinary blocks allow H4 through H6
and companions allow no headings. Code literals are supported in both modes.
`preview_workflow_markdown` raises the model's Markdown validation errors
for an invalid value. Django admin's scoped, permission-checked preview sends
those errors as HTTP 400.
`render_workflow_markdown` displays a generic fallback for an invalid stored
value. Profile and Project call the existing `render_markdown` entry point.

Migration `home.0022_workflowblock` creates an empty table. Reversing it drops
the Workflow block table and all its rows. Export any Workflow data that needs
to be retained before reversing. Existing Profile, Project, and SiteContent
rows are preserved in both directions. The migration neither reads nor deletes
media objects.
