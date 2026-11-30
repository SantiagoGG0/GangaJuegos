"""Arma el diccionario de presentación de un Juego para las plantillas del
rediseño: precios primaria/secundaria en la divisa elegida, precio anterior,
badge de descuento y fondo de carátula (imagen real o patrón rayado de
respaldo, el mismo del diseño, con un tono determinista por título)."""
from .pricing import money

# degradados de marca del rediseño
GRAD = 'linear-gradient(90deg,#FC3C00,#FC5F01 35%,#FC8B01 70%,#FCC602)'
PLUS_ART = 'linear-gradient(135deg,#FCC602,#FC8B01)'
GIFT_ART = 'linear-gradient(135deg,#0A2B66,#1A4A9E)'
GIFT_ARTS = [
    '#FCC602',
    'linear-gradient(135deg,#FCC602,#FC8B01)',
    'linear-gradient(135deg,#FCC602,#FC5F01)',
    'linear-gradient(135deg,#FC8B01,#FC5F01)',
    'linear-gradient(135deg,#FC8B01,#FC3C00)',
    'linear-gradient(135deg,#FC5F01,#FC3C00)',
    'linear-gradient(135deg,#FC3C00,#C93000)',
]


def initials(title):
    words = [w for w in title.split() if w]
    return ''.join(w[0] for w in words[:2]).upper() or '??'


def _hash(text):
    h = 0
    for ch in text:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h


def placeholder_cover(title):
    hue = _hash(title) % 360
    return (f'repeating-linear-gradient(135deg, oklch(0.88 0.05 {hue}) 0 8px, '
            f'oklch(0.84 0.06 {hue}) 8px 16px)')


def cover_url(juego):
    cover = getattr(juego, 'cover', None)
    try:
        return cover.image.url if cover and cover.image else ''
    except ValueError:
        return ''


def cover_background(juego):
    """Declaración CSS `background:...` lista para un atributo style."""
    url = cover_url(juego)
    if url:
        return f"background:#0A2B66 url('{url}') center/cover no-repeat"
    return f'background:{placeholder_cover(juego.title)}'


SOLD_OUT = 'Agotada'


def console_options(juego, currency='COP'):
    """Precios por consola para el selector (tarjeta y ficha). Una lista con una
    entrada por consola: PS5 siempre; PS4 solo en juegos PS4 y PS4/PS5."""
    from .models import CONSOLE_LABELS

    out = []
    for key in juego.consoles:
        p, p_old = juego.option(key, 'primaria')
        s, s_old = juego.option(key, 'secundaria')
        pct = juego.console_discount(key)
        out.append({
            'key': key, 'label': CONSOLE_LABELS[key],
            'prim': money(p, currency) if p else SOLD_OUT, 'prim_ok': bool(p),
            'sec': money(s, currency) if s else SOLD_OUT, 'sec_ok': bool(s),
            'prim_old': money(p_old, currency) if p_old else '', 'sec_old': money(s_old, currency) if s_old else '',
            'prim_cop': p, 'sec_cop': s,
            'disc': f'-{pct}%' if pct > 0 else '', 'disc_pct': pct,
        })
    return out


def shape_game(juego, mode='Primaria', currency='COP'):
    """`mode` se conserva por compatibilidad: el rediseño siempre muestra
    ambos precios (primaria y secundaria). Los precios de nivel superior
    (prim, sec, old…) son los de la consola por defecto (PS5) y "from" es el
    precio más bajo disponible en cualquier consola."""
    url = cover_url(juego)
    pct = juego.discount_percent
    cons = console_options(juego, currency)
    c0 = next(c for c in cons if c['key'] == juego.default_console)
    p, p_old = juego.option(c0['key'], 'primaria')
    s = juego.option(c0['key'], 'secundaria')[0]
    low = juego.min_price
    old = p_old
    return {
        'obj': juego,
        'pk': juego.pk,
        'slug': juego.slug,
        'url': f'/juego/{juego.slug}/',
        'title': juego.title,
        'plat': juego.platform,
        'platform': juego.platform,
        'genre': juego.genre,
        'initials': initials(juego.title),
        'has_cover': bool(url),
        'cover_url': url,
        'cover_bg': cover_background(juego),
        'prim': c0['prim'],
        'sec': c0['sec'],
        'from': money(low, currency) if low else SOLD_OUT,
        'old': money(old, currency) if old else '',
        'has_old': bool(old),
        'has_disc': pct > 0,
        'disc': f'-{pct}%' if pct > 0 else '',
        'disc_pct': pct,
        'prim_cop': p,
        'sec_cop': s,
        'low_cop': low,
        'available': low is not None,
        'featured': juego.featured,
        'savings': money(p - s, currency) if p and s and p > s else '',
        # selector de consola (solo juegos PS4 y PS4/PS5)
        'cons': cons,
        'cons0': c0['key'],
        'selector': len(cons) > 1,
    }


def shape_queryset(qs, mode='Primaria', currency='COP'):
    return [shape_game(g, mode, currency) for g in qs]


def mask_handle(name):
    """Usuario de una reseña para mostrar en público: solo las primeras letras
    ("diego.cst.11" -> "die•••"), para proteger la privacidad del cliente."""
    handle = (name or '').strip().lstrip('@')
    if not handle:
        return 'cliente'
    return handle[:3 if len(handle) > 4 else 1] + '•••'
