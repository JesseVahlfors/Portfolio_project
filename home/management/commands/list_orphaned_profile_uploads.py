from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS

from home.models import Profile, image_is_referenced
from home.profile_images import PROFILE_UPLOAD_DIRECTORY


class Command(BaseCommand):
    help = "List unreferenced generated profile uploads without deleting any files."

    def add_arguments(self, parser):
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS)

    def handle(self, *args, **options):
        storage = Profile._meta.get_field("profile_image").storage
        try:
            _, filenames = storage.listdir(PROFILE_UPLOAD_DIRECTORY)
        except FileNotFoundError:
            return

        for filename in sorted(filenames):
            name = f"{PROFILE_UPLOAD_DIRECTORY}/{filename}"
            if not image_is_referenced(name, options["database"]):
                self.stdout.write(name)
