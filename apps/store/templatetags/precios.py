import re

from django import template
from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe

register = template.Library()

_CODE = re.compile(r'^(.*\d) ([A-Z]{3})$')


@register.filter
def precio(text):
    """'$ 79.900 COP' → '$ 79.900 <span class="gj-cur">COP</span>': en las
    tarjetas angostas el código va más pequeño para que el precio quepa en
    una sola línea. Textos sin código ('Agotada') quedan igual."""
    text = str(text)
    m = _CODE.match(text)
    if not m:
        return conditional_escape(text)
    return mark_safe(f'{conditional_escape(m.group(1))} <span class="gj-cur">{m.group(2)}</span>')
