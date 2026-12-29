import sys
from datetime import date
from importlib.util import find_spec, module_from_spec
from io import StringIO
from unittest.mock import call, patch
from uuid import UUID

import environ
import pytest
from botocore.config import Config
from botocore.stub import ANY, Stubber
from django.core.files.storage import FileSystemStorage, storages
from django.core.management import call_command
from django.db import connection
from django.templatetags.static import static
from django.test.utils import CaptureQueriesContext
from storages.backends.s3boto3 import S3Boto3Storage

from portfolio_project.settings import common

from .management.commands import list_orphaned_project_diagram_uploads
from .models import Project, SiteContent, image_is_referenced
from .project_diagrams import DIAGRAM_UPLOAD_DIRECTORY
from .test_project_diagram_uploads import svg_upload
from .test_project_diagrams import diagram_upload

BUCKET = "synthetic-project-media"
SAVED_NAME = "project_diagrams/uploads/842ed0f0ca7d46c9a8722b56ae6c55b0.png"
BUNDLED_NAME = "home/diagrams/application-architecture.png"


def load_production_settings(monkeypatch):
    base_spec = find_spec("portfolio_project.settings.base")
    prod_spec = find_spec("portfolio_project.settings.prod")
    base = module_from_spec(base_spec)
    prod = module_from_spec(prod_spec)
    with monkeypatch.context() as isolated:
        isolated.setenv("SECRET_KEY", "synthetic-diagram-settings")
        isolated.setenv("DATABASE_URL", "postgresql://test:test@127.0.0.1/test")
        isolated.setenv("B2_APPLICATION_KEY_ID", "synthetic-access-key")
        isolated.setenv("B2_APPLICATION_KEY", "synthetic-secret-key")
        isolated.setenv("B2_BUCKET_NAME", BUCKET)
        isolated.setenv("B2_REGION_NAME", "us-west-002")
        isolated.setattr(environ.Env, "read_env", lambda *args, **kwargs: None)
        base_spec.loader.exec_module(base)
        # Give prod's relative import an isolated base without caching either module.
        isolated.setitem(sys.modules, base_spec.name, base)
        prod_spec.loader.exec_module(prod)
    return prod


@pytest.fixture
def diagram_storage(settings, monkeypatch):
    prod = load_production_settings(monkeypatch)
    settings.AWS_ACCESS_KEY_ID = "synthetic-access-key"
    settings.AWS_SECRET_ACCESS_KEY = "synthetic-secret-key"
    settings.AWS_SESSION_TOKEN = None
    settings.AWS_S3_SESSION_PROFILE = None
    settings.AWS_STORAGE_BUCKET_NAME = BUCKET
    settings.AWS_LOCATION = prod.AWS_LOCATION
    settings.AWS_S3_ENDPOINT_URL = "https://s3.example.invalid"
    settings.AWS_S3_REGION_NAME = "us-west-002"
    settings.AWS_S3_CLIENT_CONFIG = Config(request_checksum_calculation="when_required")
    settings.AWS_QUERYSTRING_AUTH = prod.AWS_QUERYSTRING_AUTH
    settings.STORAGES = {
        **prod.STORAGES,
        "staticfiles": settings.STORAGES["staticfiles"],
    }

    storage = Project._meta.get_field("diagram_1_image").storage
    assert isinstance(storage, S3Boto3Storage)
    s3 = storage.connection.meta.client
    with Stubber(s3) as stub:
        yield storage, s3, stub


def test_production_settings_fixture_skips_dotenv(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("SECURE_HSTS_SECONDS=314159\n", encoding="utf-8")
    monkeypatch.setattr(common, "BASE_DIR", tmp_path)
    monkeypatch.delenv("SECURE_HSTS_SECONDS", raising=False)

    prod = load_production_settings(monkeypatch)

    assert prod.SECURE_HSTS_SECONDS == 3600


def test_diagram_field_deconstructs_with_only_explicit_storage(diagram_storage):
    field = Project._meta.get_field("diagram_1_image")
    assert field.storage is storages["project_diagrams"]
    _, _, args, kwargs = field.deconstruct()
    assert "storage" not in kwargs

    explicit_storage = FileSystemStorage()
    explicit_field = type(field)(*args, **kwargs, storage=explicit_storage)
    assert explicit_field.storage is explicit_storage
    assert explicit_field.deconstruct()[3]["storage"] is explicit_storage


def test_saved_diagram_key_exists_in_production_storage(diagram_storage):
    storage, s3, stub = diagram_storage
    params = {"Bucket": BUCKET, "Key": f"media/{SAVED_NAME}"}
    stub.add_response(
        "head_object", {"ResponseMetadata": {"HTTPStatusCode": 200}}, params
    )
    with patch.object(s3, "head_object", wraps=s3.head_object) as head:
        exists = storage.exists(SAVED_NAME)
        assert exists is True, (
            f"exists() returned {exists} after {head.call_count} HeadObject calls"
        )
        head.assert_called_once_with(**params)
    stub.assert_no_pending_responses()
    assert storage is storages["project_diagrams"]
    assert Project._meta.get_field("diagram_2_image").storage is storage
    assert storages["default"].file_overwrite is True


@pytest.mark.django_db
@pytest.mark.parametrize(
    "factory,extension,content_type",
    [(svg_upload, "svg", "image/svg+xml"), (diagram_upload, "png", "image/png")],
)
def test_s3_put_uses_validated_content_type(diagram_storage, factory, extension, content_type):
    _, _, stub = diagram_storage
    upload = factory()
    upload.name = "browser-name.html"
    upload.content_type = "text/html"
    unique_id = UUID("5f2b1d03-fb20-4716-a1ea-cfe943ce7478")
    name = f"project_diagrams/uploads/{unique_id.hex}.{extension}"
    params = {"Bucket": BUCKET, "Key": f"media/{name}"}
    stub.add_client_error("head_object", "404", http_status_code=404, expected_params=params)
    stub.add_response(
        "put_object", {}, params | {"Body": ANY, "ContentType": content_type}
    )
    with patch("home.project_diagrams.uuid4", return_value=unique_id):
        project = Project.objects.create(
            title="Verified MIME", date_completed=date(2025, 6, 1),
            diagram_2_image=upload, diagram_2_label="Overview", diagram_2_alt="Overview",
        )
    assert project.diagram_2_image.name == name
    stub.assert_no_pending_responses()


@pytest.mark.django_db
@pytest.mark.parametrize("status", [200, 404, 403])
def test_saved_and_bundled_diagrams_on_both_pages(client, diagram_storage, status):
    storage, _, stub = diagram_storage
    project = Project.objects.create(
        title="Synthetic case study",
        date_completed=date(2025, 6, 1),
        diagram_1_image=SAVED_NAME,
        diagram_1_label="Uploaded architecture",
        diagram_1_alt="Uploaded architecture diagram",
        diagram_2_image=BUNDLED_NAME,
        diagram_2_label="Bundled architecture",
        diagram_2_alt="Bundled architecture diagram",
    )
    SiteContent.objects.filter(pk=1).update(home_proof_project=project)
    params = {"Bucket": BUCKET, "Key": f"media/{SAVED_NAME}"}
    for path in ("/", project.get_absolute_url()):
        if status == 200:
            stub.add_response("head_object", {}, params)
        else:
            stub.add_client_error(
                "head_object",
                str(status),
                http_status_code=status,
                expected_params=params,
            )

        response = client.get(path)
        assert response.status_code == 200
        assert f'src="{static(BUNDLED_NAME)}"' in response.content.decode()
        assert (f'src="{storage.url(SAVED_NAME)}"' in response.content.decode()) == (
            status == 200
        )
        stub.assert_no_pending_responses()

    project.refresh_from_db()
    assert project.diagram_1_image.name == SAVED_NAME
    assert project.diagram_2_image.name == BUNDLED_NAME


@pytest.mark.django_db
def test_orphan_inventory_lists_diagram_storage_without_writes(diagram_storage):
    storage, _, stub = diagram_storage
    orphan = "project_diagrams/uploads/orphan.png"
    prefix = "media/project_diagrams/uploads/"
    mobile_names = ("project_diagrams/uploads/one.svg", "project_diagrams/uploads/two.svg")
    Project.objects.create(
        title="Referenced diagram",
        date_completed=date(2025, 6, 1),
        diagram_1_image=SAVED_NAME,
        diagram_1_label="Architecture",
        diagram_1_alt="Architecture diagram",
        diagram_1_mobile_image=mobile_names[0],
        diagram_2_image=BUNDLED_NAME,
        diagram_2_label="Verification",
        diagram_2_alt="Verification diagram",
        diagram_2_mobile_image=mobile_names[1],
    )
    stub.add_response(
        "list_objects",
        {
            "Contents": [
                {"Key": prefix},
                *({"Key": f"media/{name}"} for name in (SAVED_NAME, orphan, *mobile_names)),
            ],
        },
        {
            "Bucket": BUCKET,
            "Prefix": prefix,
            "Delimiter": "/",
        },
    )
    output = StringIO()
    listdir = storage.listdir

    def listdir_with_empty_filename(path):
        # The pinned backend filters the exact-prefix key. Simulate a backend that exposes it.
        directories, filenames = listdir(path)
        return directories, ["", *filenames]

    with (
        patch.object(storage, "listdir", side_effect=listdir_with_empty_filename) as mock_listdir,
        patch.object(
            list_orphaned_project_diagram_uploads,
            "image_is_referenced",
            side_effect=lambda name, using: image_is_referenced(name, "default"),
        ) as reference_lookup,
        CaptureQueriesContext(connection) as queries,
    ):
        call_command(
            "list_orphaned_project_diagram_uploads", "--database", "inventory", stdout=output
        )

    mock_listdir.assert_called_once_with(DIAGRAM_UPLOAD_DIRECTORY)
    assert output.getvalue() == f"{orphan}\n"
    assert reference_lookup.call_args_list == [
        call(name, "inventory") for name in sorted((SAVED_NAME, orphan, *mobile_names))
    ]
    assert queries and all(query["sql"].startswith("SELECT ") for query in queries)
    stub.assert_no_pending_responses()
