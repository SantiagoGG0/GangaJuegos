"""Horario de atención.

Se guarda una sola vez, en hora de Colombia, y se muestra convertido a la
hora del país que el cliente eligió en el selector de país/moneda. La
conversión usa la base de datos de zonas horarias del sistema (zoneinfo), así
que los cambios de horario de verano (Chile, Paraguay, EE. UU.) se aplican
solos según la fecha del día.
"""
from datetime import datetime, time
from zoneinfo import ZoneInfo

STORE_TZ = 'America/Bogota'
OPENS = time(10, 0)
CLOSES = time(20, 0)

# código de divisa del selector → (zona horaria, cómo se nombra la hora)
COUNTRY_TZ = {
    'COP': ('America/Bogota', 'hora de Colombia'),
    'ARS': ('America/Argentina/Buenos_Aires', 'hora de Argentina'),
    'CLP': ('America/Santiago', 'hora de Chile'),
    'MXN': ('America/Mexico_City', 'hora del centro de México'),
    'PEN': ('America/Lima', 'hora de Perú'),
    'PYG': ('America/Asuncion', 'hora de Paraguay'),
    'USD': ('America/New_York', 'hora del este de EE. UU.'),
    'USDEC': ('America/Guayaquil', 'hora de Ecuador'),
    'VES': ('America/Caracas', 'hora de Venezuela'),
}


def business_hours(currency='COP', now=None):
    """'10:00 a 20:00, hora de Colombia' convertido al país de la divisa.
    Sin país conocido se muestra la hora de Colombia."""
    tz_name, label = COUNTRY_TZ.get(currency) or COUNTRY_TZ['COP']
    store_tz, target = ZoneInfo(STORE_TZ), ZoneInfo(tz_name)
    today = (now or datetime.now(store_tz)).astimezone(store_tz).date()

    def conv(t):
        return datetime.combine(today, t, tzinfo=store_tz).astimezone(target).strftime('%H:%M')
    return f'{conv(OPENS)} a {conv(CLOSES)}, {label}'
