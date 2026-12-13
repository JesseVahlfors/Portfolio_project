import home.project_links
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("home", "0020_seed_sitecontent"),
    ]

    operations = [
        migrations.AlterField(
            model_name="project",
            name="link",
            field=models.CharField(
                blank=True,
                help_text="Absolute HTTP/HTTPS URL or safe root-relative path (e.g. /JSON_parser/).",
                max_length=200,
                null=True,
                validators=[home.project_links.validate_project_link],
            ),
        ),
    ]
