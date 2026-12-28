# Restricted Workflow editor

The owner provisions a dedicated Django staff account for Workflow authorship.
Use a separate account from the owner's superuser and from any existing staff
account. The editor can add, view and change Workflow blocks, including numeric
positions, visibility, supported Markdown previews and validated image uploads.
Every saved change is published immediately. Full-page history, checkpoints,
restore, undo and deletion are reserved for the owner. Workflow bulk actions
are disabled. Workflow's
ordinary admin object-history URL also leads to owner-only recovery.

## Provisioning by the owner

Perform the following in a separately authorized environment. For rehearsals,
use the repository's isolated local PostgreSQL setup and an invented account.

1. Sign in to Django admin as the owner. Under Authentication and Authorization,
   create a dedicated group, for example `Workflow editors`.
2. Select exactly these three permissions for the group, all on the Home
   Workflow block model:
   - `home.view_workflowblock`
   - `home.add_workflowblock`
   - `home.change_workflowblock`
3. Create a new dedicated user. Set a unique username and a strong, unique
   password using the owner's approved password manager. Enable **Active** and
   **Staff status**. Leave **Superuser status** disabled.
4. Assign only the dedicated group. Leave the user's direct permissions empty.
   Inspect both the group permissions and direct user permissions, including
   all group memberships. The effective permission set must contain exactly the
   three codenames above. Never add delete, Profile, Project, SiteContent,
   Authentication and Authorization, or recovery permissions.
5. Save and re-open the user and group to confirm the persisted flags and
   permissions. In a disposable environment, verify a separate authenticated
   session shows Workflow blocks, allows authoring and denies other model
   admin and recovery URLs. Check the owner session still has recovery access.
   The automated HTTP tests cover both direct and group grants; the group is
   the recommended repeatable provisioning method.

## Credential handoff

After the owner authorizes a credential handoff, share the admin sign-in URL and
username through the agreed channel. Transfer the password separately through
an approved secure password-sharing mechanism with only the intended recipient.
Keep credentials and session cookies out of source, GitHub, screenshots, logs,
chat transcripts and verification records. The recipient should sign in using
only the dedicated account and change its password using Django's own password
change page if required by the handoff arrangement. The owner should retain
independent recovery access via their own superuser. Browser login by an agent
requires a separately authorized isolated experiment before relying on it.

## Revocation and retirement

1. In the user's admin record, clear Active and save to revoke access. For
   permission-only revocation, remove the dedicated group membership and any
   direct Workflow grants; also inspect all other groups for inherited grants.
   Removing one grant does not revoke a permission still granted elsewhere.
2. Check the persisted flags and effective grants. In an isolated rehearsal,
   reuse a previously authenticated browser session for a fresh admin request.
   Deactivation redirects to sign-in; removing effective Workflow grants
   denies Workflow access. Verify a fresh save and Markdown preview also fail.
   A request that already passed the mutation service's locked authority check
   may finish. Review recent revisions if revoking during a pending edit.
3. Retain the inactive account for attribution while appropriate. If the owner
   later deletes the retired account, Workflow revision actor references become
   null and the saved actor username and historical snapshots remain available
   for owner recovery. Django's ordinary admin activity log has its own user
   lifecycle. Keep the durable Workflow history as the recovery record.

Restricted editors share 160 retained revisions (including baseline revision
0) and 80 distinct retained image keys. The owner's ceilings are 200 and 100;
explicit owner restore may append beyond the revision ceiling. No-op edits and
non-increasing image-key edits follow the mutation service's documented limits.
If editor capacity is reached, ask the owner to assess the retained history
and media. See [Workflow history and recovery](architecture.md#workflow-page-history-and-recovery).

## Authoring and publishing

Use the dedicated editor account and the Workflow blocks list in Django admin.
Before a work session, agree on the content and ask the owner to create a named
checkpoint at the current revision. The checkpoint records the whole page,
including hidden blocks. It does not publish or change the last-updated date.
Keep a local copy of the proposed text and source diagrams during the session.

For the homepage AI Workflows teaser, choose **Workflow Overview** when adding
a block, or open the existing Overview to edit it. Enter plain text in the
introduction and three heading and description pairs. With **Visible** selected,
one save publishes the copy on the homepage only. Clearing **Visible** withdraws
the teaser and retains the block for future edits. The homepage section keeps
its heading and link. Ask the owner to approve the copy before saving a
bot-authored overview.

For detailed Workflow content, use the other block types:

1. Add a Heading for each section (H2 or H3). The public page supplies the H1.
   Use H3 for subsections of an H2 and keep a logical reading order. Section
   anchors are stable for the lifetime of a heading and across recovery.
2. Add Markdown blocks for prose. Use paragraphs, lists, meaningful links,
   code and emphasis. Use H4 for headings within Markdown. Raw HTML and
   embedded Markdown images are unsupported. Preview and check the rendered
   text before saving. For paired image companion text, use no headings or
   embedded images.
3. Export diagrams from the source editor as PNG or WebP (JPEG for photos).
   Keep the source separately. Ensure text is legible at mobile widths, use
   sufficient contrast, and include meaningful alternative text describing the
   diagram's purpose. Add a caption or prose explanation for details that are
   difficult to convey in alt text. Avoid confidential data in pixels or text.
   Choose Standard, Wide or Paired depending on the figure and accompanying text.
   Uploads accept JPEG, PNG and WebP up to 5 MiB, are validated and re-encoded
   at full resolution, and must also fit the output limit.
4. Set numeric positions (for example 10, 20, 30) with gaps for later insertions.
   Equal positions use creation time and UUID as tie-breakers. To hide a block,
   clear Visible. Saving any block publishes immediately if visible. There is
   no separate draft or batch publication operation. Check the public page
   after each change, including the section navigation and image rendering.
   The owner controls site-level Workflow SEO fields in SiteContent.
5. To replace a diagram, edit its image block and select the new file. The old
   object is retained for historical recovery. If interrupted, sign back in and
   inspect the current page and revision before continuing. On a stale conflict,
   keep the submitted text locally, reopen the latest form, reconcile changes,
   and select the file again if needed. Avoid repeatedly submitting stale forms.

The page permits 100 blocks, 20 images and 256 KiB aggregate Markdown, with
100 KiB per value. Hidden blocks and companion text count. A warning at 80% of
an applicable limit signals that the editor should coordinate remaining work
with the owner. Stop and escalate a capacity rejection. The owner reserve is
for necessary work and recovery. No automatic history or media pruning exists.

## Owner recovery and media audit

In Workflow page history, select a named checkpoint or revision and inspect
its comparison with the current page. Confirm restore using the current
revision token. The restore replaces the entire live page, including hidden
blocks, positions, stable IDs, timestamps and saved image keys, and appends
an attributed revision. Undo last restore restores the preceding whole-page
revision and appends another revision. Check the public page and history after
each operation. If another writer changes the page during confirmation, reopen
history and review the new comparison before confirming again.

A required missing image or failed storage probe blocks restore or undo.
Recover the exact expected image from a verified backup before retrying, or
select a complete revision. A restore away from missing media can succeed while
undo back to that state may fail. Recovery changes the current page only.
Previously published image URLs can remain accessible even after hiding,
replacement or removal. For confidential material or takedown, immediately
contact the owner, assess known URLs, retained history, backups and storage,
and obtain separate authorization for any irreversible removal. Removing a
historically referenced object can make recovery to that revision impossible.

The owner may separately authorize a read-only audit using
`python manage.py list_orphaned_workflow_uploads` against the intended database
and Workflow storage configuration. Pause and drain writers first, verify the
configured bucket and `media/workflow_images/uploads/` prefix, and retain a
fresh independent backup and private audit record. The report lists candidate
keys only, checking visible and hidden rows and every retained revision. It
fails closed for invalid history or listing failures. Independently recheck
all current and historical references and the exact object versions before any
separately approved cleanup. Never use a broad prefix delete or delete based on
age alone. Do not schedule automatic deletion or retention pruning. A report
may be stale if writers resume, so repeat the verification before acting.

While running code older than migration 0023, deactivate retired accounts
instead of deleting them. Older code may not know about the actor foreign keys
in retained history and deletion can fail. Resume account deletion only with
history-aware code and after the owner has reviewed the attribution impact.

An isolated agent authoring experiment is optional and separately authorized.
Use a synthetic editor and a manual trigger first. Record observed behavior
and permissions before considering any additional automation.
