"""Ofertas de juegos (pestaña Ofertas del panel).

Una oferta se guarda directamente en el juego: el precio actual pasa a ser
el "precio anterior" (tachado en la tienda) y el nuevo precio es el
descontado. Quitar la oferta —a mano o porque pasó su fecha de término—
restaura el precio anterior."""
import time

from django.utils import timezone

from .models import Juego


def _round100(value):
    return int(round(value / 100.0)) * 100


# (precio, precio antes) de cada opción: PS5 y PS4 (las de PS4 solo cuentan en juegos PS4 y PS4/PS5)
PRICE_PAIRS = [
    ('price_primary', 'old_price_primary'), ('price_secondary', 'old_price_secondary'),
    ('price_primary_ps4', 'old_price_primary_ps4'), ('price_secondary_ps4', 'old_price_secondary_ps4'),
]
OFFER_FIELDS = [f for pair in PRICE_PAIRS for f in pair] + ['oferta_termina']


def apply_offer(juego, pct, ends=None):
    """Aplica un descuento de `pct`% sobre el precio base de cada opción con
    precio (si ya estaba en oferta, sobre su precio anterior, no se apila).
    Las opciones agotadas (sin precio) no se tocan."""
    pct = max(1, min(int(pct), 95))
    for price_f, old_f in PRICE_PAIRS:
        price = getattr(juego, price_f)
        if not price:
            continue
        base = getattr(juego, old_f) or price
        setattr(juego, old_f, base)
        setattr(juego, price_f, _round100(base * (1 - pct / 100)))
    juego.oferta_termina = ends
    juego.save(update_fields=OFFER_FIELDS)


def remove_offer(juego):
    for price_f, old_f in PRICE_PAIRS:
        old = getattr(juego, old_f)
        if old and getattr(juego, price_f):
            setattr(juego, price_f, old)
        setattr(juego, old_f, None)
    juego.oferta_termina = None
    juego.save(update_fields=OFFER_FIELDS)


_LAST_CHECK = {'at': 0.0}


def expire_offers(force=False):
    """Retira las ofertas cuya fecha de término ya pasó. Se llama en cada
    request de la tienda pero solo consulta la base como máximo una vez por
    minuto."""
    now = time.monotonic()
    if not force and now - _LAST_CHECK['at'] < 60:
        return
    _LAST_CHECK['at'] = now
    try:
        for juego in Juego.objects.filter(oferta_termina__lt=timezone.localdate()):
            remove_offer(juego)
    except Exception:  # noqa: BLE001 — nunca debe romper una página
        pass
