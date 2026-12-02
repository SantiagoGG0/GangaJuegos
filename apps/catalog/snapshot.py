"""Caché en memoria del catálogo activo.

Con miles de juegos, consultar y "dar forma" a todo el catálogo en cada
página (menú, conteos por género, rieles del home, catálogo…) era lo que más
tiempo de servidor costaba. Aquí se calcula una sola vez por proceso y se
reutiliza hasta que el catálogo cambia.

Cómo se invalida entre los workers de gunicorn: cualquier cambio en juegos,
carátulas, videos del hero o tasas de cambio llama a `bump()` (vía señales,
ver apps.py), que reescribe un archivo testigo. Cada request compara la fecha
de modificación de ese archivo (un `stat`, microsegundos) y, si cambió, ese
proceso descarta su caché. Además, por seguridad, la caché vence sola a los
`TTL` segundos.

Precalentado: cuando un proceso rehace su caché, un hilo en segundo plano
prepara también las demás divisas (precios, menú y JSON del catálogo, ver
`register_warmup`). Así cambiar de país no espera a que se calculen los
precios de todo el catálogo en esa moneda."""
import logging
import os
import threading
import time

from django.conf import settings

log = logging.getLogger(__name__)

TTL = 3600
_state = {'stamp': None, 'at': 0.0, 'data': {}}
_warmups = []


def register_warmup(fn):
    """Registra una función que precalienta la caché (se llama en un hilo
    aparte después de cada reconstrucción)."""
    if fn not in _warmups:
        _warmups.append(fn)


def _run_warmups(stamp):
    time.sleep(getattr(settings, 'CATALOG_WARMUP_DELAY', 0.5))  # que termine primero el request que la disparó
    for fn in list(_warmups):
        if _state['stamp'] != stamp:  # el catálogo volvió a cambiar: ese otro hilo se encarga
            return
        try:
            fn()
        except Exception:  # noqa: BLE001 — precalentar nunca debe romper nada
            log.exception('No se pudo precalentar la caché del catálogo')


def _stamp_path():
    return getattr(settings, 'CATALOG_STAMP_FILE', settings.BASE_DIR / '.catalog_version')


def _current_stamp():
    try:
        return os.stat(_stamp_path()).st_mtime_ns
    except OSError:
        return 0


def bump(**kwargs):
    """Marca el catálogo como cambiado para todos los procesos."""
    _state['stamp'] = None
    try:
        with open(_stamp_path(), 'w', encoding='ascii') as fh:
            fh.write(str(time.time_ns()))
    except OSError:
        pass


def version():
    """Versión actual del catálogo (sirve para URLs cacheables)."""
    cached('__version__', lambda: None)
    return _state['stamp'] or 0


def cached(key, builder):
    now = time.monotonic()
    stamp = _current_stamp()
    if stamp != _state['stamp'] or now - _state['at'] > TTL:
        _state.update(stamp=stamp, at=now, data={})
        if _warmups and getattr(settings, 'CATALOG_WARMUP', True):
            threading.Thread(target=_run_warmups, args=(stamp,), daemon=True, name='catalog-warmup').start()
    data = _state['data']
    if key not in data:
        data[key] = builder()
    return data[key]


def active_games():
    """Juegos activos con su carátula, ordenados por título. No mutar."""
    from .models import Juego
    return cached('games', lambda: list(Juego.objects.filter(active=True).select_related('cover').order_by('title')))


def shaped_games(currency):
    """{pk: shape_game(...)} de todos los juegos activos en la divisa dada. No mutar."""
    from .presentation import shape_game
    from .pricing import clear_rates_cache

    def build():
        clear_rates_cache()  # que los precios usen las tasas recién guardadas
        return {g.pk: shape_game(g, currency=currency) for g in active_games()}
    return cached(('shaped', currency), build)


def counts():
    """Cuántos juegos y ofertas hay en el catálogo activo. Es la única fuente
    de estas cifras (home, menú, meta description, catálogo): todas salen de
    la misma lista de juegos activos, así que nunca se contradicen."""
    def build():
        games = active_games()
        return {
            'games': len(games),
            'deals': sum(1 for g in games if g.discount_percent > 0),
            'PS5': sum(1 for g in games if 'PS5' in g.platform),
            'PS4': sum(1 for g in games if 'PS4' in g.platform),
        }
    return cached('counts', build)
