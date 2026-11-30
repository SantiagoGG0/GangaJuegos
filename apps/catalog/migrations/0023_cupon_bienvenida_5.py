"""Cupón de bienvenida: pasa de 10% a 5%.

Se crea BIENVENIDO5 (5%, mismas condiciones de uso y vencimiento que
BIENVENIDO10), pasa a ser el cupón anunciado en la tienda y BIENVENIDO10 queda
oculto (no se borra: conserva su historial de usos, se puede reactivar desde
el panel)."""
from decimal import Decimal

from django.db import migrations

SITE_SETTINGS_PK = 2


def forwards(apps, schema_editor):
    Cupon = apps.get_model('catalog', 'Cupon')
    SiteSettings = apps.get_model('catalog', 'SiteSettings')
    old = Cupon.objects.filter(code__iexact='BIENVENIDO10').first()
    if not old:
        return
    Cupon.objects.get_or_create(code='BIENVENIDO5', defaults={
        'tipo': 'porcentaje', 'valor': Decimal('5'), 'usos_max': old.usos_max, 'vence': old.vence, 'activo': True,
    })
    old.activo = False
    old.save(update_fields=['activo'])
    SiteSettings.objects.filter(pk=SITE_SETTINGS_PK, promo_coupon__iexact='BIENVENIDO10').update(promo_coupon='BIENVENIDO5')


def backwards(apps, schema_editor):
    Cupon = apps.get_model('catalog', 'Cupon')
    SiteSettings = apps.get_model('catalog', 'SiteSettings')
    Cupon.objects.filter(code__iexact='BIENVENIDO10').update(activo=True)
    SiteSettings.objects.filter(pk=SITE_SETTINGS_PK, promo_coupon__iexact='BIENVENIDO5').update(promo_coupon='BIENVENIDO10')


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0022_precios_por_consola'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
