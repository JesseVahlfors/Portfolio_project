"""Django's command-line utility for administrative tasks."""
import os
import sys
from argparse import ArgumentParser


def main():
    """Run administrative tasks."""
    if sys.argv[1:2] == ["test"]:
        test_settings = "portfolio_project.settings.test"
        parser = ArgumentParser(add_help=False)
        parser.add_argument("--settings", default=test_settings)
        options, _ = parser.parse_known_args(sys.argv[2:])
        if options.settings != test_settings:
            parser.error(f"Portfolio tests require {test_settings}.")
        os.environ["DJANGO_SETTINGS_MODULE"] = test_settings
    else:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "portfolio_project.settings.dev")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
