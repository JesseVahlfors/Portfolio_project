from django.db import migrations


def seed_site_content(apps, schema_editor):
    SiteContent = apps.get_model("home", "SiteContent")
    db_alias = schema_editor.connection.alias
    SiteContent.objects.using(db_alias).get_or_create(
        pk=1,
        defaults={
            "home_about_heading": "ABOUT ME",
            "home_projects_heading": "PROJECTS",
            "home_projects_intro": "Here are some of the projects that I have worked on.",
            "home_contact_heading": "CONTACT",
            "home_contact_intro": (
                "If you have any questions or would like to work together, "
                "send me a message and I’ll get back to you."
            ),
            "projects_heading": "PROJECTS",
            "projects_intro": (
                "A collection of projects I've built while developing my skills in "
                "software development, from backend applications and APIs to "
                "full-stack web projects and interactive applications."
            ),
            "default_seo_description": (
                "Welcome to the portfolio of Jesse Vahlfors, a software developer."
            ),
            "home_seo_title": "",
            "home_seo_description": "",
            "projects_seo_title": "",
            "projects_seo_description": "",
        },
    )


def unseed_site_content(apps, schema_editor):
    SiteContent = apps.get_model("home", "SiteContent")
    db_alias = schema_editor.connection.alias
    SiteContent.objects.using(db_alias).filter(pk=1).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("home", "0019_profile_hero_headline_profile_professional_role_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_site_content, unseed_site_content),
    ]
