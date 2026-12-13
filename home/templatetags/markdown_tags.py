from django import template

from home.markdown import render_markdown as render_safe_markdown

register = template.Library()


@register.filter(name="render_markdown")
def render_markdown_filter(value):
    """Render restricted Markdown through the shared sanitizer boundary."""
    return render_safe_markdown(value)
