from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def rs(v):
    """1250000 -> ₹12,50,000"""
    v = Decimal(v or 0)
    whole, frac = f"{abs(v):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return ("-" if v < 0 else "") + "₹" + tail + ("" if frac == "00" else "." + frac)


@register.simple_tag
def ink(color):
    """Black or white text, whichever can be read on this college colour."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#16211f" if (r * 299 + g * 587 + b * 114) / 1000 > 150 else "#ffffff"


@register.filter
def get_item(d, key):
    return d.get(key) if hasattr(d, "get") else None


@register.simple_tag(takes_context=True)
def tr(context, text, **values):
    """English text in Telugu or Hindi on student pages. Values are escaped, the rest is plain text."""
    from django.utils.html import conditional_escape, format_html
    from ..i18n import lang_of, translate
    lang = context.get("_lang")
    if lang is None:
        lang = lang_of(context.get("request"), context)
        context.dicts[0]["_lang"] = lang
    out = translate(text, lang)
    if not values:
        return conditional_escape(out)
    return format_html(out, **values)


@register.simple_tag(takes_context=True)
def langbar(context):
    """English · తెలుగు · हिंदी: links that keep the page and switch its language."""
    from django.utils.html import format_html, mark_safe
    from ..i18n import LANGS, lang_of
    request = context.get("request")
    now = context.get("_lang") or lang_of(request, context)
    parts = []
    for code, name in LANGS:
        if code == now:
            parts.append(format_html("<b>{}</b>", name))
        else:
            q = request.GET.copy()
            q["lang"] = code
            parts.append(format_html('<a href="?{}" lang="{}">{}</a>', q.urlencode(), code, name))
    return mark_safe('<p class="langbar small">' + " · ".join(str(p) for p in parts) + "</p>")
