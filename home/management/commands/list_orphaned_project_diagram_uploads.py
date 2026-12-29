from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS

from home.models import Project, image_is_referenced
from home.project_diagrams import DIAGRAM_UPLOAD_DIRECTORY


class Command(BaseCommand):
    help = "List unreferenced project diagram uploads without deleting any files."

    def add_arguments(self, parser):
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS)

    def handle(self, *args, **options):
        storage = Project._meta.get_field("diagram_1_image").storage
        try:
            _, filenames = storage.listdir(DIAGRAM_UPLOAD_DIRECTORY)
        except FileNotFoundError:
            return

        for filename in sorted(filenames):
            if not filename:
                continue
            name = f"{DIAGRAM_UPLOAD_DIRECTORY}/{filename}"
            if not image_is_referenced(name, options["database"]):
                self.stdout.write(name)
