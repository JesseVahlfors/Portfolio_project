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
