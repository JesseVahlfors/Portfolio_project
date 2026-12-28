# Public editorial ownership

Django admin saves publish these fields immediately. Use the owner account for
Site content and Projects. The dedicated [Workflow editor](workflow-editor.md)
can publish the homepage Workflow Overview with its existing Workflow grants.

| Surface | Editorial source | Django admin permissions |
| --- | --- | --- |
| Homepage hero proof | **Site content → Homepage sections → Homepage proof project** (`SiteContent.home_proof_project`) selects the case study. The selected `Project` supplies its title, public detail URL, and usable diagrams. Featured status governs the project list independently. | An active staff account needs `home.change_sitecontent` to save the selection. `home.view_sitecontent` allows reading and change also permits viewing. The singleton has add and delete disabled even for the superuser. |
| Homepage proof, lead featured card and project detail diagrams | **Projects → Diagram 1 / Diagram 2** (`diagram_1_*` and `diagram_2_*`). Each slot has a label, image, optional caption and alt text. An image requires a label and meaningful alt text. The homepage proof uses the label for its heading and tab. The figure on each surface uses the saved image, alt text and caption. | An active staff account needs `home.change_project` to edit an existing project. `home.view_project` allows reading and change also permits viewing. Adding or deleting the project itself uses `home.add_project` or `home.delete_project`, respectively. There is no separate diagram permission. |
| Homepage AI Workflows teaser | **Workflow blocks → Workflow Overview**. One block supplies `overview_intro`, the three `overview_heading_1`–`overview_heading_3` and `overview_description_1`–`overview_description_3` pairs, and `is_visible`. The homepage renders the saved copy as plain text. | The restricted active staff editor receives `home.view_workflowblock`, `home.add_workflowblock` and `home.change_workflowblock`. Adding uses the add grant and editing uses the change grant. The superuser has deletion and page recovery. A Workflow-only editor has no Site content or Project access. |

Clearing the proof selection restores the featured-work link. A selected project
with a valid detail URL retains its case-study link when it has zero usable
diagrams. A missing upload omits the corresponding figure on each surface.
Replace an image by uploading a new one and withdraw it with the image field's
clear control. The lead featured card uses its project thumbnail when present
and can otherwise use its first usable diagram.

Clearing the Overview's **Is visible** checkbox withdraws its copy from the homepage
and keeps its singleton available for editing. With no visible Overview, the
homepage keeps the AI Workflows heading and link. AI Workflows still renders
its own introduction and visible detail blocks. It shows its empty-state
message when there are no visible detail blocks, including when a visible
Overview is the only saved block.

Templates and JavaScript own presentation and functional wording. This includes
hero link labels, the project detail section labels, the AI Workflows heading,
link and empty state, semantic figures and lists, responsive layout and proof
tab behavior. The home hero headline and introduction are separately editable
in **Profile → Homepage hero**. A refresh should continue reading editorial
values from their saved records.

## Visual refresh checklist

- [ ] Trace each changed section to its editorial field, shared component or
  functional template label. Exercise the real admin form with distinctive
  synthetic values. Check the public output after saving, replacing and
  withdrawing the content, including relevant missing-file and zero-data states.
- [ ] Verify save and read access using the intended staff grants. Check that
  the restricted Workflow account still receives a denial on Project and Site
  content admin paths and that Workflow recovery remains owner-only.
- [ ] Check heading hierarchy, meaningful alt text, figure captions, list
  semantics, keyboard navigation and focus. For two proof diagrams, check tab
  names, selected state and panel relationships. Verify both figures remain
  readable with JavaScript disabled.
- [ ] Capture before and after evidence with the same synthetic data and
  viewport sizes, including narrow and wide layouts. Include the populated and
  empty or withdrawn states and keep credentials and private material out.
- [ ] Run the query assertions for anonymous homepage and AI Workflows
  requests. Both have a four-query budget in the covered populated and empty
  states. The homepage reads at most one visible Overview row and AI Workflows
  reads the visible detailed blocks in one query. For changed project detail
  rendering, compare query counts before and after with representative data.

The [project diagram tests](../home/test_project_diagrams.py) and
[Workflow admin tests](../home/test_workflow_admin.py) provide admin-to-public
examples. The [public Workflow tests](../home/test_public_workflows.py) cover
the empty states and public rendering budget.

## Demo prose audit disposition

The existing audit leaves demo prose in its current code-owned templates.
Making demo copy editable or expanding the demo UI requires separate scoped
approval.
