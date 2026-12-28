"""Django admin forms and recovery views for the shared Workflow page."""

import logging
from functools import wraps

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.contrib.admin.widgets import AdminTextareaWidget
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.text import Truncator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import workflow_mutations as mutations
from .admin_markdown import MarkdownPreviewAdminMixin
from .markdown import (
    WorkflowMarkdownMode,
    preview_workflow_markdown,
    render_workflow_markdown,
)
from .models import (
    WORKFLOW_CHECKPOINT_NAME_MAX,
    WORKFLOW_OVERVIEW_FIELDS,
    WORKFLOW_POSITION_MAX,
    WorkflowBlock,
    WorkflowPageRevision,
)
from .workflow_images import WorkflowImageStorageError, workflow_image_storage
from .workflow_restore_media import WorkflowImageMissing
from .workflow_snapshots import WorkflowHistoryError, decode_revision

logger = logging.getLogger(__name__)
Type = WorkflowBlock.Type
TEMPLATE = "admin/home/workflowblock/"
TYPE_FIELDS = {
    Type.HEADING: ("heading_level", "heading_text"),
    Type.MARKDOWN: ("body_markdown",),
    Type.IMAGE: ("image_layout", "image_alt", "image_caption", "body_markdown"),
    Type.OVERVIEW: WORKFLOW_OVERVIEW_FIELDS,
}
PREVIEW_MODES = {
    Type.MARKDOWN: WorkflowMarkdownMode.MARKDOWN,
    Type.IMAGE: WorkflowMarkdownMode.IMAGE_COMPANION,
}


class RevisionForm(forms.Form):
    expected_revision = forms.IntegerField(
        min_value=0, max_value=2**63 - 1, widget=forms.HiddenInput
    )


class CheckpointForm(RevisionForm):
    name = forms.CharField(
        label="Checkpoint name", max_length=WORKFLOW_CHECKPOINT_NAME_MAX
    )


class BlockForm(RevisionForm):
    def __init__(
        self, *args, block_type, block=None, editing=False, readonly=False, **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.content_fields = ("is_visible", *TYPE_FIELDS[block_type])
        if block_type != Type.OVERVIEW:
            self.content_fields = ("position", *self.content_fields)
        for name in self.content_fields:
            model_field = WorkflowBlock._meta.get_field(name)
            self.fields[name] = model_field.formfield()
            if block is not None:
                self.initial[name] = getattr(block, name)
        self.initial.setdefault("is_visible", True)
        if "position" in self.fields:
            self.fields["position"] = forms.IntegerField(
                min_value=0,
                max_value=WORKFLOW_POSITION_MAX,
                required=editing,
                help_text=(
                    "Lower positions come first. Use a value from 0 to 1,000,000."
                    if editing
                    else "Leave blank to append after all blocks, including hidden blocks."
                ),
            )
        self.fields["is_visible"].help_text = "Show this block on the public page."
        if block_type == Type.OVERVIEW:
            self.fields["is_visible"].help_text = "Show this overview in the homepage AI Workflows section."
            for name in WORKFLOW_OVERVIEW_FIELDS:
                field = self.fields[name]
                field.required = True
                field.help_text = f"Plain text. Maximum {field.max_length} characters."
        if block_type == Type.HEADING:
            self.fields["heading_level"].required = True
            self.fields["heading_text"].required = True
            self.initial.setdefault("heading_level", 2)
        if block_type in PREVIEW_MODES:
            body = self.fields["body_markdown"]
            body.widget = AdminTextareaWidget(attrs={"rows": 10})
            body.strip = False
            body.required = block_type == Type.MARKDOWN
        if block_type == Type.IMAGE:
            self.fields["image_layout"].required = True
            self.fields["image_alt"].required = True
            self.initial.setdefault("image_layout", WorkflowBlock.ImageLayout.STANDARD)
            self.fields["body_markdown"].label = "Paired layout Markdown"
            self.fields["body_markdown"].help_text = (
                "Required for Paired. Clear this field for Standard or Wide. "
                "Use no headings or embedded images and keep the text within 100 KiB UTF-8."
            )
            if not readonly:
                self.fields["upload"] = forms.FileField(
                    label="Replace image" if editing else "Upload image",
                    required=not editing,
                    widget=forms.FileInput(
                        attrs={
                            "accept": "image/jpeg,image/png,image/webp",
                            "data-workflow-upload": "",
                        }
                    ),
                    help_text="Choose a JPEG, PNG or WebP image. Maximum 5 MiB.",
                )
                self.order_fields(
                    ("expected_revision", "position", "is_visible", "upload")
                )
        if readonly:
            del self.fields["expected_revision"]
            for field in self.fields.values():
                field.disabled = True


def _type(value):
    try:
        return Type(value)
    except ValueError:
        raise Http404("Unknown Workflow block type.") from None


def _owner_view(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = request.user
        if not (user.is_active and user.is_staff and user.is_superuser):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped


def _error_fields(form, error):
    if hasattr(error, "error_dict"):
        for name, errors in error.error_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, error)


def _run_mutation(form, mutate):
    """Translate service rejections after its transaction and compensation finish."""
    try:
        return mutate(), 200
    except ValidationError as error:
        _error_fields(form, error)
        return None, 400
    except mutations.WorkflowLockTimeout:
        form.add_error(None, "The Workflow page is busy. Wait a moment and retry.")
        return None, 503
    except mutations.WorkflowConflict:
        form.add_error(
            None,
            ValidationError(
                "The Workflow page changed after you opened this form. Open the latest "
                "version, review the saved changes and reapply your edits there.",
                code="stale_revision",
            ),
        )
        return None, 409
    except WorkflowImageMissing:
        form.add_error(
            None,
            "An image required by this revision is missing. Recover the media or "
            "choose another revision with available images.",
        )
        return None, 409
    except WorkflowImageStorageError:
        form.add_error(
            None,
            "Media storage could not complete the request. Retry when it is available.",
        )
        return None, 503
    except WorkflowHistoryError:
        form.add_error(
            None,
            "Workflow content or history failed an integrity check. Ask the owner "
            "to investigate the database and retained media before retrying.",
        )
        return None, 409
    except DatabaseError:
        form.add_error(
            None,
            "The database did not confirm the operation. Open the latest version "
            "and check what was saved before retrying.",
        )
        return None, 503


def _compare(current, target):
    live = {row["id"]: row for row in current.payload["blocks"]} if current else {}
    selected = {row["id"]: row for row in target.payload["blocks"]}
    changes = []
    for identifier, row in selected.items():
        if identifier not in live:
            changes.append(("Add", None, row, ()))
        elif row != live[identifier]:
            before = live[identifier]
            fields = [
                WorkflowBlock._meta.get_field(name).verbose_name
                for name in (
                    "position",
                    "is_visible",
                    *TYPE_FIELDS[Type(row["block_type"])],
                    "image_key",
                )
                if before.get(name) != row.get(name)
            ]
            changes.append(("Change", before, row, fields))
    changes.extend(
        ("Remove", row, None, ())
        for identifier, row in live.items()
        if identifier not in selected
    )
    return changes


def _capacity(limits):
    return [
        (label, used, limit, used * 5 >= limit * 4) for label, used, limit in limits
    ]


class WorkflowBlockAdmin(MarkdownPreviewAdminMixin, admin.ModelAdmin):
    markdown_field_name = "body_markdown"
    actions = None
    list_editable = ()
    save_as = False
    view_on_site = False
    list_display = ("summary", "block_type", "position", "is_visible", "heading_anchor")
    list_filter = ("block_type", "is_visible")
    change_list_template = TEMPLATE + "change_list.html"

    @admin.display(description="Summary")
    def summary(self, obj):
        value = (
            obj.overview_intro or obj.heading_text or obj.image_alt
            or " ".join(obj.body_markdown.split())
        )
        return Truncator(value).chars(95)

    @admin.display(description="Heading anchor")
    def heading_anchor(self, obj):
        return obj.anchor

    def has_delete_permission(self, request, obj=None):
        user = request.user
        return user.is_active and user.is_staff and user.is_superuser

    def _url(self, name, *args):
        return reverse(
            f"admin:home_workflowblock_{name}",
            args=args,
            current_app=self.admin_site.name,
        )

    def _landing(self, request):
        if self.has_view_or_change_permission(request):
            return self._url("changelist")
        return self._url("add")

    def _render(self, request, template, title, *, status=200, **context):
        request.current_app = self.admin_site.name
        return TemplateResponse(
            request,
            TEMPLATE + template + ".html",
            {
                **self.admin_site.each_context(request),
                "title": title,
                "back_url": self._landing(request),
                "history_url": self._url("page_history")
                if self.has_delete_permission(request)
                else None,
                "opts": self.opts,
                **context,
            },
            status=status,
        )

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(
            request,
            {
                **(extra_context or {}),
                "workflow_history_url": (
                    self._url("page_history")
                    if self.has_delete_permission(request)
                    else None
                ),
            },
        )

    def render_preview(self, request, obj, markdown_text):
        mode = request.GET.get("mode")
        if mode not in PREVIEW_MODES.values():
            raise ValidationError("Choose a Workflow Markdown preview mode.")
        if obj is not None and PREVIEW_MODES.get(obj.block_type) != mode:
            raise ValidationError(
                "This preview mode does not match the saved block type."
            )
        return preview_workflow_markdown(markdown_text, mode=mode)

    def get_urls(self):
        custom = [
            path(
                "page-history/",
                self.admin_site.admin_view(self.page_history),
                name="home_workflowblock_page_history",
            ),
            path(
                "page-history/checkpoint/",
                self.admin_site.admin_view(self.checkpoint_view),
                name="home_workflowblock_checkpoint",
            ),
            path(
                "page-history/<int:number>/",
                self.admin_site.admin_view(self.revision_view),
                name="home_workflowblock_revision",
            ),
            path(
                "page-history/<int:number>/restore/",
                self.admin_site.admin_view(self.restore_view),
                name="home_workflowblock_restore",
            ),
            path(
                "page-history/<int:number>/undo/",
                self.admin_site.admin_view(self.undo_view),
                name="home_workflowblock_undo",
            ),
        ]
        return custom + super().get_urls()

    def _notify(self, request, result, success):
        self.message_user(request, success, messages.SUCCESS)
        for warning in result.warnings:
            self.message_user(
                request, f"Workflow capacity: {warning}.", messages.WARNING
            )

    def _log(self, request, log, *args):
        # This is deliberately separate from the durable service transaction.
        try:
            log(request, *args)
        except Exception as error:
            logger.warning(
                "Workflow admin audit log failed (%s).", type(error).__name__
            )
            self.message_user(
                request,
                "The Workflow change was saved. The admin activity log could not be updated.",
                messages.WARNING,
            )

    @transaction.non_atomic_requests
    def add_view(self, request, form_url="", extra_context=None):
        return self.changeform_view(
            request, form_url=form_url, extra_context=extra_context
        )

    @transaction.non_atomic_requests
    def change_view(self, request, object_id, form_url="", extra_context=None):
        return self.changeform_view(request, object_id, form_url, extra_context)

    @method_decorator([csrf_protect, require_http_methods(["GET", "HEAD", "POST"])])
    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        # Do not call ModelAdmin.changeform_view: it wraps POST in a transaction.
        adding = object_id is None
        writing = request.method == "POST"
        may_edit = (
            self.has_add_permission(request)
            if adding
            else self.has_change_permission(request)
        )
        if not may_edit and (
            adding or writing or not self.has_view_permission(request)
        ):
            raise PermissionDenied
        if writing and "_saveasnew" in request.POST:
            raise PermissionDenied

        obj = None
        expected = None
        if may_edit and not writing:
            # Capture before reading the block, so an intervening append makes the
            # displayed token stale rather than pairing old values with a new token.
            expected = mutations.current_workflow_revision(request.user)
        if adding:
            selected = request.GET.get("type")
            if selected is None and not writing:
                return self._render(
                    request,
                    "choose_type",
                    "Add Workflow block",
                    choices=[
                        (choice.label, f"{self._url('add')}?type={choice}")
                        for choice in Type
                    ],
                )
            block_type = _type(selected)
        else:
            obj = self.get_object(request, unquote(object_id))
            if obj is None and not writing:
                raise Http404("Workflow block does not exist.")
            if obj is not None:
                allowed = (
                    self.has_change_permission(request, obj)
                    if may_edit
                    else self.has_view_permission(request, obj)
                )
                if not allowed:
                    raise PermissionDenied
            # This posted value only rebuilds a rejected form for a deleted row.
            block_type = (
                Type(obj.block_type) if obj else _type(request.POST.get("display_type"))
            )

        form = BlockForm(
            request.POST if writing else None,
            request.FILES if writing else None,
            block_type=block_type,
            block=obj,
            editing=not adding,
            readonly=not may_edit,
            initial={"expected_revision": expected},
        )
        reload_url = request.path
        if adding:
            reload_url += f"?type={block_type}"
        mode = PREVIEW_MODES.get(block_type)
        preview_available = bool(mode and may_edit and (adding or obj is not None))
        if preview_available:
            self.configure_preview(form.fields["body_markdown"], obj, mode=mode)
        status = 200
        if writing:
            status = 400
            if form.is_valid():
                clean = form.cleaned_data
                fields = {name: clean[name] for name in form.content_fields}
                if adding:
                    result, status = _run_mutation(
                        form,
                        lambda: mutations.add_block(
                            request.user,
                            expected_revision=clean["expected_revision"],
                            block_type=block_type,
                            fields=fields,
                            upload=clean.get("upload"),
                        ),
                    )
                else:
                    result, status = _run_mutation(
                        form,
                        lambda: mutations.change_block(
                            request.user,
                            expected_revision=clean["expected_revision"],
                            block_id=unquote(object_id),
                            fields=fields,
                            upload=clean.get("upload"),
                        ),
                    )
                if result is not None:
                    self._notify(
                        request,
                        result,
                        "Workflow block saved."
                        if result.changed
                        else "No Workflow changes were needed.",
                    )
                    if result.changed:
                        logged_block = obj or WorkflowBlock(
                            id=result.block_id, block_type=block_type
                        )
                        if adding:
                            self._log(
                                request,
                                self.log_addition,
                                logged_block,
                                "Added through the Workflow mutation service.",
                            )
                        else:
                            self._log(
                                request,
                                self.log_change,
                                logged_block,
                                "Saved through the Workflow mutation service.",
                            )
                    if (
                        "_continue" in request.POST
                        and self.has_view_or_change_permission(request)
                    ):
                        return redirect(self._url("change", result.block_id))
                    return redirect(self._landing(request))
            if obj is None and not adding:
                reload_url = self._landing(request)
            if request.FILES and "upload" in form.fields:
                form.add_error(
                    "upload",
                    "Choose the file again before submitting. Your text is still in the form.",
                )

        image_url = None
        if obj and obj.image_key:
            try:
                image_url = workflow_image_storage().url(obj.image_key)
            except Exception as error:
                logger.warning(
                    "Workflow admin image URL unavailable (%s).", type(error).__name__
                )
        saved_preview = (
            render_workflow_markdown(obj.body_markdown, mode=mode)
            if obj and mode and obj.body_markdown
            else ""
        )
        return self._render(
            request,
            "edit",
            f"{'Add' if adding else 'Change' if may_edit else 'View'} Workflow block",
            status=status,
            workflow_block=obj,
            block_type=block_type,
            block_label=block_type.label,
            form=form,
            writable=may_edit,
            image_url=image_url,
            preview=saved_preview,
            preview_available=preview_available,
            media=self.media,
            reload_url=reload_url if status in {409, 503} else None,
            delete_url=self._url("delete", obj.pk)
            if obj and self.has_delete_permission(request)
            else None,
            can_continue=self.has_view_or_change_permission(request),
            **(extra_context or {}),
        )

    @transaction.non_atomic_requests
    @method_decorator([_owner_view, require_http_methods(["GET", "HEAD", "POST"])])
    def delete_view(self, request, object_id, extra_context=None):
        # The default delete view opens an outer transaction and deletes via the ORM.
        writing = request.method == "POST"
        expected = (
            None if writing else mutations.current_workflow_revision(request.user)
        )
        obj = self.get_object(request, unquote(object_id))
        if obj is None and not writing:
            raise Http404("Workflow block does not exist.")
        form = RevisionForm(
            request.POST if writing else None, initial={"expected_revision": expected}
        )
        status = 200
        if writing:
            status = 400
            if form.is_valid():
                result, status = _run_mutation(
                    form,
                    lambda: mutations.delete_block(
                        request.user,
                        expected_revision=form.cleaned_data["expected_revision"],
                        block_id=unquote(object_id),
                    ),
                )
                if result is not None:
                    if obj:
                        self._log(request, self.log_deletions, [obj])
                    self._notify(request, result, "Workflow block deleted.")
                    return redirect(self._url("changelist"))
        return self._render(
            request,
            "confirm",
            "Delete Workflow block",
            status=status,
            form=form,
            deleting=True,
            workflow_block=obj,
            block_summary=self.summary(obj) if obj else "",
            reload_url=request.path if obj else self._url("changelist"),
            cancel_url=self._url("change", obj.pk) if obj else self._url("changelist"),
            **(extra_context or {}),
        )

    @method_decorator([_owner_view, require_safe])
    def history_view(self, request, object_id, extra_context=None):
        return redirect(self._url("page_history"))

    def _history(self, request, *, checkpoint_form=None, status=200):
        history = mutations.workflow_history(
            request.user, page_number=request.GET.get("page")
        )
        latest, totals, limits, reservations = mutations.workflow_history_usage(
            request.user, history
        )
        expected = latest.number if latest else 0
        if checkpoint_form is None:
            checkpoint_form = CheckpointForm(initial={"expected_revision": expected})
        return self._render(
            request,
            "history",
            "Workflow revision history",
            status=status,
            page=history,
            latest=latest,
            totals=totals,
            limits=_capacity(limits),
            reservations=_capacity(reservations),
            checkpoint_form=checkpoint_form,
            checkpoint_url=self._url("checkpoint"),
            undo_url=(
                self._url("undo", latest.number)
                if latest and latest.action == WorkflowPageRevision.Action.RESTORE
                else None
            ),
        )

    @method_decorator([_owner_view, require_safe])
    def page_history(self, request):
        return self._history(request)

    @transaction.non_atomic_requests
    @method_decorator(_owner_view)
    def checkpoint_view(self, request):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        form = CheckpointForm(request.POST)
        status = 400
        if form.is_valid():
            result, status = _run_mutation(
                form,
                lambda: mutations.create_checkpoint(
                    request.user,
                    expected_revision=form.cleaned_data["expected_revision"],
                    name=form.cleaned_data["name"],
                ),
            )
            if result is not None:
                self._notify(
                    request, result, f"Checkpoint saved for revision {result.revision}."
                )
                return redirect(self._url("page_history"))
        return self._history(request, checkpoint_form=form, status=status)

    @method_decorator([_owner_view, require_safe])
    def revision_view(self, request, number):
        revision = get_object_or_404(WorkflowPageRevision, pk=number)
        try:
            page, blocks = decode_revision(revision)
        except WorkflowHistoryError:
            return self._history_error(request)
        return self._render(
            request,
            "revision",
            f"Workflow revision {number}",
            revision=revision,
            image_keys=sorted(page.image_keys),
            blocks=blocks,
            restore_url=self._url("restore", number),
        )

    def _history_error(self, request):
        return self._render(
            request, "history_error", "Workflow history unavailable", status=409
        )

    @transaction.non_atomic_requests
    @method_decorator([_owner_view, require_http_methods(["GET", "HEAD", "POST"])])
    def restore_view(self, request, number):
        return self._confirm_restore(request, number)

    @transaction.non_atomic_requests
    @method_decorator([_owner_view, require_http_methods(["GET", "HEAD", "POST"])])
    def undo_view(self, request, number):
        get_object_or_404(
            WorkflowPageRevision.objects.defer("payload"),
            pk=number,
            action=WorkflowPageRevision.Action.RESTORE,
        )
        return self._confirm_restore(request, number - 1, undo_of=number)

    def _confirm_restore(self, request, target_number, *, undo_of=None):
        observed = mutations.current_workflow_revision(request.user)
        undo = undo_of is not None
        initial = undo_of if undo else observed
        title = "Undo Workflow restore" if undo else "Restore Workflow revision"
        history_url = self._url("page_history")
        reload_url = history_url if undo else request.path
        writing = request.method == "POST"
        form = RevisionForm(
            request.POST if writing else None, initial={"expected_revision": initial}
        )
        valid = writing and form.is_valid()
        expected = form.cleaned_data["expected_revision"] if valid else initial

        def stale_confirmation():
            return self._render(
                request,
                "confirm",
                title,
                status=409,
                form=form,
                undo=undo,
                stale_confirmation=True,
                reload_url=reload_url,
                cancel_url=history_url,
            )

        if expected != observed or (undo and undo_of != observed):
            return stale_confirmation()

        target = get_object_or_404(WorkflowPageRevision, pk=target_number)
        status = 400 if writing else 200
        if valid:
            result, status = _run_mutation(
                form,
                lambda: mutations.restore_revision(
                    request.user,
                    expected_revision=expected,
                    target_revision=target_number,
                ),
            )
            if result is not None:
                self._notify(
                    request,
                    result,
                    f"Workflow restored to revision {target_number}."
                    if result.changed
                    else "This revision already matches the Workflow page.",
                )
                return redirect(history_url)
            if (
                form.has_error(NON_FIELD_ERRORS, "stale_revision")
                or mutations.current_workflow_revision(request.user) != expected
            ):
                return stale_confirmation()

        history = mutations.workflow_history(request.user)
        _, _, limits, reservations = mutations.workflow_history_usage(
            request.user, history
        )
        current = WorkflowPageRevision.objects.filter(pk=expected).first()
        try:
            target_page, _ = decode_revision(target)
            current_page, _ = decode_revision(current) if current else (None, ())
        except WorkflowHistoryError:
            return self._history_error(request)
        return self._render(
            request,
            "confirm",
            title,
            status=status,
            form=form,
            undo=undo,
            current=current,
            confirmed_revision=expected,
            target=target,
            changes=_compare(current_page, target_page),
            limits=_capacity(limits),
            reservations=_capacity(reservations),
            reload_url=reload_url,
            cancel_url=history_url,
        )
