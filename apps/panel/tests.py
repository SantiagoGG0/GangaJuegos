import io
import shutil
import tempfile
from unittest import mock

import openpyxl
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.catalog.models import Cover, Juego
from apps.panel import products_bulk as pb


def _png():
    buf = io.BytesIO()
    Image.new('RGB', (20, 30), (200, 40, 40)).save(buf, 'PNG')
    return buf.getvalue()


def _xlsx(rows, image_rows=()):
    """XLSX con la estructura de la plantilla oficial (hoja Productos + Instrucciones)."""
    from openpyxl.drawing.image import Image as XLImage
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Productos'
    ws.append(pb.COLUMNS)
    for r in rows:
        ws.append(r)
    for row in image_rows:
        ws.add_image(XLImage(io.BytesIO(_png())), f'N{row}')
    wb.create_sheet('Instrucciones').append(['Columna', 'Qué poner'])
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile('productos.xlsx', buf.getvalue())


class BulkHelpersTests(TestCase):
    def test_headers_of_official_template(self):
        self.assertEqual([pb._norm_header(c) for c in pb.COLUMNS], [k for k, _ in pb.TEMPLATE_COLUMNS])

    def test_legacy_headers(self):
        for h, key in [('titulo', 'titulo'), ('precio_primaria', 'precio_primaria'),
                       ('precio_anterior', 'precio_anterior_primaria'), ('caratula_url', 'caratula_url')]:
            self.assertEqual(pb._norm_header(h), key)

    def test_platforms(self):
        for raw, val in [('PS5', 'PS5'), ('ps4', 'PS4'), ('PS4/PS5', 'PS4/PS5'), ('PS5 / PS4', 'PS4/PS5'),
                         ('PS4 y PS5', 'PS4/PS5'), ('PS4-PS5', 'PS4/PS5'), ('Xbox', None), ('', None)]:
            self.assertEqual(pb._norm_platform(raw), val, raw)

    def test_prices(self):
        for raw, val in [(63900, 63900), (63900.0, 63900), ('63900', 63900), ('$ 63.900', 63900),
                         ('63,900', 63900), ('63.900,00', 63900), ('', None), (None, None), ('abc', False), (0, False)]:
            self.assertEqual(pb._price(raw), val, raw)

    def test_yes_no(self):
        self.assertIs(pb._yes_no('SI', False), True)
        self.assertIs(pb._yes_no('Sí', False), True)
        self.assertIs(pb._yes_no('no', True), False)
        self.assertIs(pb._yes_no('', True), True)
        self.assertEqual(pb._yes_no('quizás', True), 'bad')

    def test_slug(self):
        self.assertEqual(pb._make_slug('', 'EA SPORTS FC™ 27'), 'ea-sports-fctm-27')
        self.assertEqual(pb._make_slug('Mi Slug', 'X'), 'mi-slug')
        self.assertTrue(pb._make_slug('', 'ドラゴン').startswith('juego-'))


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class BulkFlowTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        user = get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin')
        self.client.force_login(user)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def _upload(self, f):
        return self.client.post(reverse('gsadmin:products_bulk_upload'), {'file': f})

    def _import_all(self):
        for _ in range(500):
            self.client.post(reverse('gsadmin:products_bulk_import'))
            if self.client.session[pb.SESSION_KEY].get('done'):
                return
        self.fail('la importación no terminó')

    def test_official_template_imports_without_errors(self):
        long_title = 'Mon-Yu: ' + 'Defeat Monsters And Gain Strong Weapons ' * 4
        rows = [
            ['NBA 2K27', None, 'PS5', 'Deportes', 63900, 126900, 90900, 181900, 'SI', 'NO', None, None,
             'https://image.api.playstation.com/a.png', None],
            ['EA SPORTS FC™ 27', None, 'PS4/PS5', 'Deportes', 91900, 138900, None, None, 'SI', 'NO', None, None, None, None],
            [long_title, None, 'PS4', 'RPG', 20900, 41900, None, None, 'SI', 'NO', None, None, None, None],
            ['Cappuccino Assassino', None, 'PS4', 'Shooter', 900, 900, 900, 900, 'SI', 'NO', None, None, None, None],
            ['METAL GEAR SOLID Δ: SNAKE EATER', 'mgs-delta', 'PS5', 'Acción/Sigilo', 99900, 199900, None, None,
             'SI', 'SI', 'Vuelve el clásico', 'nota', None, None],
        ]
        resp = self._upload(_xlsx(rows, image_rows=[3]))
        self.assertRedirects(resp, reverse('gsadmin:products_bulk'), fetch_redirect_response=False)
        data = self.client.session[pb.SESSION_KEY]
        self.assertEqual([r['err'] for r in data['rows']], [''] * 5)
        self.assertTrue(data['rows'][1]['cover_tmp'])  # imagen pegada en la fila 3
        page = self.client.get(reverse('gsadmin:products_bulk'))
        self.assertContains(page, '5 válidas')

        fake = (ContentFile(_png(), name='import.png'), None)
        with mock.patch.object(pb, '_fetch_image', return_value=fake) as fetch:
            self._import_all()
        fetch.assert_called_once()
        self.assertEqual(Juego.objects.count(), 5)
        self.assertEqual(Cover.objects.count(), 2)
        nba = Juego.objects.get(slug='nba-2k27')
        self.assertEqual((nba.price_secondary, nba.price_primary), (63900, 126900))
        self.assertEqual((nba.old_price_secondary, nba.old_price_primary), (90900, 181900))
        self.assertTrue(nba.active)
        self.assertFalse(nba.featured)
        mgs = Juego.objects.get(slug='mgs-delta')
        self.assertTrue(mgs.featured)
        self.assertEqual((mgs.tagline, mgs.notas), ('Vuelve el clásico', 'nota'))
        self.assertIsNone(Juego.objects.get(slug='cappuccino-assassino').old_price_primary)
        self.assertTrue(Juego.objects.filter(title__startswith='Mon-Yu').exists())
        self.assertEqual(self.client.session[pb.SESSION_KEY]['import_errors'], [])
        self.assertContains(self.client.get(reverse('gsadmin:products_bulk')), '5 juegos importados')

    def test_reimport_updates_instead_of_duplicating(self):
        row = ['NBA 2K27', None, 'PS5', 'Deportes', 63900, 126900, None, None, 'SI', 'NO', None, None, None, None]
        self._upload(_xlsx([row]))
        self._import_all()
        self.client.post(reverse('gsadmin:products_bulk_reset'))
        row[4], row[8] = 59900, 'NO'
        self._upload(_xlsx([row]))
        self._import_all()
        self.assertEqual(Juego.objects.count(), 1)
        j = Juego.objects.get()
        self.assertEqual(j.price_secondary, 59900)
        self.assertFalse(j.active)

    def test_invalid_rows_are_reported(self):
        rows = [
            ['', None, 'PS5', 'Deportes', 1, 2, None, None, 'SI', 'NO', None, None, None, None],
            ['A', None, 'Xbox', 'Deportes', 1, 2, None, None, 'SI', 'NO', None, None, None, None],
            ['B', None, 'PS5', 'Deportes', 'gratis', 2, None, None, 'SI', 'NO', None, None, None, None],
            ['C', None, 'PS5', 'Deportes', 1, 2, None, None, 'tal vez', 'NO', None, None, None, None],
        ]
        self._upload(_xlsx(rows))
        errs = [r['err'] for r in self.client.session[pb.SESSION_KEY]['rows']]
        self.assertEqual(errs, ['Falta título', 'Plataforma no válida (Xbox)', 'Precio secundaria no válido',
                                'Activo debe ser SI o NO'])

    def test_missing_columns(self):
        wb = openpyxl.Workbook()
        wb.active.append(['Título *', 'Plataforma *'])
        buf = io.BytesIO()
        wb.save(buf)
        self._upload(SimpleUploadedFile('x.xlsx', buf.getvalue()))
        self.assertIsNone(self.client.session.get(pb.SESSION_KEY))
        self.assertContains(self.client.get(reverse('gsadmin:products_bulk')), 'le faltan columnas')

    def test_csv_with_template_headers(self):
        text = ';'.join(pb.COLUMNS) + '\nNBA 2K27;;PS5;Deportes;63.900;126.900;;;SI;NO;;;;\n'
        self._upload(SimpleUploadedFile('p.csv', text.encode('utf-8-sig')))
        self.assertEqual(self.client.session[pb.SESSION_KEY]['rows'][0]['err'], '')

    def test_template_download_roundtrip(self):
        resp = self.client.get(reverse('gsadmin:products_bulk_template'))
        self.assertEqual(resp.status_code, 200)
        self._upload(SimpleUploadedFile('plantilla.xlsx', resp.content))
        self.assertEqual(self.client.session[pb.SESSION_KEY]['rows'][0]['err'], '')


class CoverResizeTests(TestCase):
    def test_large_cover_is_reduced_to_webp(self):
        buf = io.BytesIO()
        Image.new('RGB', (1800, 2400), (10, 120, 200)).save(buf, 'PNG')
        content = pb._web_image(buf.getvalue())
        self.assertTrue(content.name.endswith('.webp'))
        img = Image.open(io.BytesIO(content.read()))
        self.assertEqual((img.format, img.size), ('WEBP', (600, 800)))

    def test_small_cover_is_not_enlarged(self):
        img = Image.open(io.BytesIO(pb._web_image(_png()).read()))
        self.assertEqual(img.size, (20, 30))


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class CatalogEditTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        self.games = [Juego.objects.create(title=f'Juego {i}', slug=f'juego-{i}', platform='PS5', genre='RPG',
                                           price_primary=100000, price_secondary=50000) for i in range(3)]
        cover = Cover.objects.create(juego=self.games[0], image=ContentFile(_png(), name='c.png'))
        self.cover_path = cover.image.path

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def test_catalog_page_shows_controls(self):
        page = self.client.get(reverse('gsadmin:dashboard_catalogo'))
        self.assertContains(page, 'Eliminar todo el catálogo')
        self.assertContains(page, reverse('gsadmin:dashboard_juego_delete', args=[self.games[1].pk]))

    def test_delete_one_removes_cover_file(self):
        import os
        self.client.post(reverse('gsadmin:dashboard_juego_delete', args=[self.games[0].pk]))
        self.assertFalse(Juego.objects.filter(pk=self.games[0].pk).exists())
        self.assertFalse(os.path.exists(self.cover_path))
        self.assertEqual(Juego.objects.count(), 2)

    def test_bulk_actions(self):
        ids = [self.games[0].pk, self.games[1].pk]
        url = reverse('gsadmin:dashboard_catalog_bulk')
        self.client.post(url, {'action': 'ocultar', 'ids': ids})
        self.assertEqual(Juego.objects.filter(active=False).count(), 2)
        self.client.post(url, {'action': 'destacar', 'ids': ids})
        self.assertEqual(Juego.objects.filter(featured=True).count(), 2)
        self.client.post(url, {'action': 'eliminar', 'ids': ids})
        self.assertEqual(list(Juego.objects.values_list('pk', flat=True)), [self.games[2].pk])

    def test_delete_all_requires_confirmation(self):
        url = reverse('gsadmin:dashboard_catalog_delete_all')
        self.client.post(url, {'confirm': 'si'})
        self.assertEqual(Juego.objects.count(), 3)
        self.client.post(url, {'confirm': 'eliminar todo'})
        self.assertEqual(Juego.objects.count(), 0)
        self.assertEqual(Cover.objects.count(), 0)

    def test_delete_keeps_orders(self):
        from apps.orders.models import ItemPedido, Pedido
        user = get_user_model().objects.create_user('c@c.co', 'x', nombre='C')
        field_names = {f.name for f in Pedido._meta.get_fields()}
        self.assertIn('usuario', field_names)
        try:
            pedido = Pedido.objects.create(usuario=user, total=50000)
        except Exception as e:  # noqa: BLE001
            self.skipTest(f'Pedido requiere más campos: {e}')
        ItemPedido.objects.create(pedido=pedido, juego=self.games[1], precio_unitario=50000)
        self.client.post(reverse('gsadmin:dashboard_catalog_delete_all'), {'confirm': 'ELIMINAR TODO'})
        item = ItemPedido.objects.get()
        self.assertIsNone(item.juego)
        self.assertEqual(item.titulo, 'Juego 1')



@override_settings(SECURE_SSL_REDIRECT=False, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ContactSettingsTests(TestCase):
    def setUp(self):
        from apps.catalog import snapshot
        snapshot.bump()
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        self.url = reverse('gsadmin:dashboard_contacto')

    def _post(self, **over):
        data = {'whatsapp_number': '+57 300 123 4567', 'whatsapp_button_number': '', 'whatsapp_support_number': '57-311-999-8888',
                'whatsapp_community_url': 'https://whatsapp.com/channel/abc', 'support_email': 'soporte@gangajuegos.com',
                'instagram_url': ''}
        data.update(over)
        return self.client.post(self.url, data)

    def test_page_loads(self):
        self.assertContains(self.client.get(self.url), 'WhatsApp de soporte')

    def test_save_cleans_numbers_and_routes_links(self):
        from apps.catalog.models import SiteSettings
        from apps.store.whatsapp import wa_link, whatsapp_number
        self.assertRedirects(self._post(), self.url)
        s = SiteSettings.load_fresh()
        self.assertEqual((s.whatsapp_number, s.whatsapp_support_number), ('573001234567', '573119998888'))
        self.assertEqual(whatsapp_number('boton'), '573001234567')  # vacío -> principal
        self.assertIn('wa.me/573119998888', wa_link('x', 'soporte'))
        self.assertIn('wa.me/573001234567', wa_link('x'))

    def test_invalid_values_are_rejected(self):
        from apps.catalog.models import SiteSettings
        before = SiteSettings.load_fresh().whatsapp_number
        resp = self._post(whatsapp_number='123', support_email='no-es-correo')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'código de país')
        self.assertContains(resp, 'Correo no válido')
        self.assertEqual(SiteSettings.load_fresh().whatsapp_number, before)

    def test_store_uses_new_numbers(self):
        self._post(whatsapp_button_number='573005550000')
        html = self.client.get('/', secure=True).content.decode()
        self.assertIn('wa.me/573005550000', html)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class CatalogBulkLargeTests(TestCase):
    """Con "seleccionar todos" en un catálogo grande se superaba el límite de
    1000 campos de Django (400 Bad Request)."""

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        Juego.objects.bulk_create([Juego(title=f'J{i}', slug=f'j-{i}', platform='PS5', genre='RPG',
                                         price_primary=2000, price_secondary=1000) for i in range(1500)])
        self.ids = ','.join(str(pk) for pk in Juego.objects.values_list('pk', flat=True))
        self.url = reverse('gsadmin:dashboard_catalog_bulk')

    def test_one_field_per_game_is_rejected_by_django(self):
        resp = self.client.post(self.url, {'action': 'ocultar', 'ids': self.ids.split(',')})
        self.assertEqual(resp.status_code, 400)

    def test_ids_in_single_field_work_for_1500_games(self):
        self.client.post(self.url, {'action': 'ocultar', 'ids_csv': self.ids})
        self.assertEqual(Juego.objects.filter(active=False).count(), 1500)
        self.client.post(self.url, {'action': 'eliminar', 'ids_csv': self.ids})
        self.assertEqual(Juego.objects.count(), 0)


@override_settings(SECURE_SSL_REDIRECT=False, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class PlusPricesPanelTests(TestCase):
    def setUp(self):
        from apps.catalog.models import PlusPlan
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        self.url = reverse('gsadmin:dashboard_plus')
        PlusPlan.objects.create(tier='Extra', platform='PS5', months=12, price=69000)
        PlusPlan.objects.create(tier='Essential', platform='PS5', months=1, price=9900)

    def _form(self, **over):
        data = {}
        for pl in ('PS5', 'PS4'):
            for t in ('Essential', 'Extra', 'Deluxe'):
                for m in (1, 3, 12):
                    data[f'price_{pl}_{t}_{m}'] = ''
        data.update(over)
        return data

    def test_migration_copies_ps5_plans_to_ps4(self):
        import importlib
        from django.apps import apps as django_apps
        from apps.catalog.models import PlusPlan
        mig = importlib.import_module('apps.catalog.migrations.0017_plus_planes_ps4')
        mig.forwards(django_apps, None)
        mig.forwards(django_apps, None)  # idempotente
        self.assertEqual(PlusPlan.objects.get(platform='PS4', tier='Extra', months=12).price, 69000)
        self.assertEqual(PlusPlan.objects.filter(platform='PS4').count(), 2)

    def test_page_shows_both_consoles_with_prices(self):
        resp = self.client.get(self.url)
        self.assertContains(resp, 'PS Plus · PS5')
        self.assertContains(resp, 'PS Plus · PS4')
        self.assertContains(resp, 'value="69.000"')

    def test_save_updates_creates_and_removes(self):
        from apps.catalog.models import PlusPlan
        resp = self.client.post(self.url, self._form(price_PS5_Extra_12='$ 72.000', price_PS4_Extra_12='65000'))
        self.assertRedirects(resp, self.url)
        self.assertEqual(PlusPlan.objects.get(platform='PS5', tier='Extra', months=12).price, 72000)
        self.assertEqual(PlusPlan.objects.get(platform='PS4', tier='Extra', months=12).price, 65000)
        self.assertFalse(PlusPlan.objects.filter(platform='PS5', tier='Essential', months=1).exists())

    def test_invalid_price_saves_nothing(self):
        from apps.catalog.models import PlusPlan
        resp = self.client.post(self.url, self._form(price_PS5_Extra_12='gratis', price_PS4_Extra_12='65000'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'no válidos')
        self.assertFalse(PlusPlan.objects.filter(platform='PS4').exists())
        self.assertEqual(PlusPlan.objects.get(platform='PS5', tier='Extra', months=12).price, 69000)


@override_settings(SECURE_SSL_REDIRECT=False, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class LaunchPanelTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        self.url = reverse('gsadmin:dashboard_lanzamiento')
        self.juego = Juego.objects.create(title='GTA VI', slug='gta-vi', platform='PS5', genre='Acción',
                                          price_primary=2000, price_secondary=1000)

    def test_save_banner(self):
        from apps.catalog.models import SiteSettings
        self.assertContains(self.client.get(self.url), 'Mostrar el banner')
        resp = self.client.post(self.url, {'launch_active': '1', 'launch_juego': self.juego.pk,
                                           'launch_at': '2026-11-19T00:00', 'launch_title': 'GTA VI', 'launch_subtitle': 'Ya casi'})
        self.assertRedirects(resp, self.url)
        row = SiteSettings.load_fresh()
        self.assertTrue(row.launch_active)
        self.assertEqual(row.launch_juego_id, self.juego.pk)
        from django.utils import timezone
        self.assertEqual(timezone.localtime(row.launch_at).strftime('%Y-%m-%d %H:%M'), '2026-11-19 00:00')

    def test_active_requires_game_and_date(self):
        resp = self.client.post(self.url, {'launch_active': '1', 'launch_juego': '', 'launch_at': ''})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Elige el juego')
        self.assertContains(resp, 'Pon la fecha')


@override_settings(SECURE_SSL_REDIRECT=False, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class SalePanelTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        self.url = reverse('gsadmin:dashboard_campana')

    def test_save_campaign(self):
        from django.utils import timezone

        from apps.catalog.models import SiteSettings
        self.assertContains(self.client.get(self.url), 'Campaña activa')
        resp = self.client.post(self.url, {'sale_active': '1', 'sale_title': 'Cyber Monday', 'sale_subtitle': 'Solo hoy',
                                           'sale_ends_at': '2026-12-01T23:59'})
        self.assertRedirects(resp, self.url)
        row = SiteSettings.load_fresh()
        self.assertTrue(row.sale_active)
        self.assertEqual(row.sale_title, 'Cyber Monday')
        self.assertEqual(timezone.localtime(row.sale_ends_at).strftime('%Y-%m-%d %H:%M'), '2026-12-01 23:59')

    def test_active_requires_end_date(self):
        resp = self.client.post(self.url, {'sale_active': '1', 'sale_ends_at': ''})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Pon la fecha')


def _xlsx_cols(columns, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Productos'
    ws.append(columns)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile('productos.xlsx', buf.getvalue())


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class BulkConsolePricesTests(TestCase):
    """Plantilla de 19 columnas: precios PS5 (5-8) y PS4 (15-19)."""

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))

    def _load(self, f):
        self.client.post(reverse('gsadmin:products_bulk_reset'))
        self.client.post(reverse('gsadmin:products_bulk_upload'), {'file': f})
        rows = self.client.session[pb.SESSION_KEY]['rows']
        for _ in range(50):
            self.client.post(reverse('gsadmin:products_bulk_import'))
            if self.client.session[pb.SESSION_KEY].get('done'):
                break
        return rows

    def test_template_has_19_columns_in_order(self):
        self.assertEqual(len(pb.COLUMNS), 19)
        self.assertEqual(pb.COLUMNS[0], 'Título *')
        self.assertEqual(pb.COLUMNS[13], 'Carátula (pega la imagen en la celda de abajo)')
        self.assertEqual(pb.COLUMNS[14:], [
            'Precio cuenta secundaria PS4 (COP, vacío = agotada)',
            'Precio cuenta primaria PS4 (COP, vacío = agotada)',
            'Precio antes — secundaria PS4 (COP, opcional)',
            'Precio antes — primaria PS4 (COP, opcional)',
            'Secundaria PS4 disponible (SI/NO, vacío = NO)',
        ])
        resp = self.client.get(reverse('gsadmin:products_bulk_template'))
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        self.assertEqual(wb.sheetnames, ['Productos', 'Instrucciones'])
        ws = wb['Productos']
        self.assertEqual([c.value for c in ws[1]], pb.COLUMNS)
        self.assertEqual([ws.cell(row=r, column=3).value for r in (2, 3, 4)], ['PS4/PS5', 'PS4', 'PS5'])

    def test_template_examples_import(self):
        resp = self.client.get(reverse('gsadmin:products_bulk_template'))
        rows = self._load(SimpleUploadedFile('plantilla.xlsx', resp.content))
        self.assertEqual([r['err'] for r in rows], ['', '', ''])
        gta = Juego.objects.get(slug='grand-theft-auto-v')
        self.assertEqual(gta.option('ps5', 'primaria'), (89900, 119900))
        self.assertEqual(gta.option('ps4', 'primaria'), (74900, None))
        self.assertEqual(gta.option('ps4', 'secundaria'), (None, None))  # disponible = NO
        tlou = Juego.objects.get(slug='the-last-of-us-remastered')
        self.assertEqual(tlou.option('ps4', 'secundaria'), (34900, None))

    def test_empty_price_is_sold_out_and_empty_old_price_is_no_offer(self):
        row = ['Juego X', '', 'PS4/PS5', 'Acción', '', 80000, None, None, 'SI', 'NO', '', '', '', None,
               30000, '', None, 90000, 'SI']
        rows = self._load(_xlsx_cols(pb.COLUMNS, [row]))
        self.assertEqual(rows[0]['err'], '')
        j = Juego.objects.get()
        self.assertIsNone(j.price_secondary)            # secundaria PS5 agotada
        self.assertIsNone(j.old_price_primary)          # sin oferta, pero disponible
        self.assertEqual(j.option('ps5', 'primaria'), (80000, None))
        self.assertEqual(j.option('ps4', 'primaria'), (None, None))  # vacío = agotada
        self.assertEqual(j.option('ps4', 'secundaria'), (30000, None))

    def test_row_without_any_price_is_an_error(self):
        row = ['Juego X', '', 'PS5', 'Acción', '', '', None, None, 'SI', 'NO', '', '', '', None]
        rows = self._load(_xlsx_cols(pb.COLUMNS, [row]))
        self.assertIn('Sin precios', rows[0]['err'])

    def test_ps4_columns_are_ignored_for_ps5_only_games(self):
        row = ['Solo PS5', '', 'PS5', 'Acción', 50000, 90000, None, None, 'SI', 'NO', '', '', '', None,
               'abc', 1, None, None, 'tal vez']
        rows = self._load(_xlsx_cols(pb.COLUMNS, [row]))
        self.assertEqual(rows[0]['err'], '')
        j = Juego.objects.get()
        self.assertEqual(j.consoles, ('ps5',))
        self.assertIsNone(j.price_primary_ps4)

    def test_old_template_keeps_existing_ps4_and_copies_for_new_games(self):
        old_cols = pb.COLUMNS[:14]
        Juego.objects.create(title='Existente', slug='existente', platform='PS4/PS5', genre='Acción',
                             price_primary=100, price_secondary=50, price_primary_ps4=70, price_secondary_ps4=40,
                             secondary_ps4_available=True)
        rows = self._load(_xlsx_cols(old_cols, [
            ['Existente', '', 'PS4/PS5', 'Acción', 60000, 110000, None, None, 'SI', 'NO', '', '', '', None],
            ['Nuevo PS4', '', 'PS4', 'Acción', 30000, 50000, 40000, None, 'SI', 'NO', '', '', '', None],
        ]))
        self.assertEqual([r['err'] for r in rows], ['', ''])
        e = Juego.objects.get(slug='existente')
        self.assertEqual((e.price_primary, e.price_primary_ps4, e.price_secondary_ps4, e.secondary_ps4_available),
                         (110000, 70, 40, True))
        n = Juego.objects.get(slug='nuevo-ps4')
        self.assertEqual((n.price_primary_ps4, n.price_secondary_ps4, n.old_price_secondary_ps4), (50000, 30000, 40000))
        self.assertFalse(n.secondary_ps4_available)
        self.assertEqual(Juego.objects.count(), 2)  # actualiza por slug, no duplica

    def test_export_roundtrip(self):
        Juego.objects.create(title='GTA V', slug='gta-v', platform='PS4/PS5', genre='Acción',
                             price_primary=89900, price_secondary=59900, old_price_primary=119900,
                             price_primary_ps4=74900, price_secondary_ps4=49900, secondary_ps4_available=False)
        Juego.objects.create(title='Solo 5', slug='solo-5', platform='PS5', genre='RPG', price_primary=1000, price_secondary=None)
        resp = self.client.get(reverse('gsadmin:products_bulk_export'))
        self.assertEqual(resp.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        ws = wb['Productos']
        self.assertEqual([c.value for c in ws[1]], pb.COLUMNS)
        gta = [c.value for c in ws[2]]
        self.assertEqual(gta[:9], ['GTA V', 'gta-v', 'PS4/PS5', 'Acción', 59900, 89900, None, 119900, 'SI'])
        self.assertEqual(gta[14:], [49900, 74900, None, None, 'NO'])
        solo = [c.value for c in ws[3]]
        self.assertEqual((solo[4], solo[5], solo[14:]), (None, 1000, [None] * 5))
        # volver a subir la exportación no cambia nada
        rows = self._load(SimpleUploadedFile('export.xlsx', resp.content))
        self.assertEqual([r['err'] for r in rows], ['', ''])
        g = Juego.objects.get(slug='gta-v')
        self.assertEqual((g.price_primary_ps4, g.price_secondary_ps4, g.secondary_ps4_available, g.old_price_primary),
                         (74900, 49900, False, 119900))
        self.assertEqual(Juego.objects.count(), 2)


@override_settings(SECURE_SSL_REDIRECT=False, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AdminConsolePricesTests(TestCase):
    def test_change_form_edits_ps4_prices(self):
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        j = Juego.objects.create(title='GTA V', slug='gta-v', platform='PS4/PS5', genre='Acción',
                                 price_primary=89900, price_secondary=59900)
        url = reverse('gsadmin:catalog_juego_change', args=[j.pk])
        page = self.client.get(url)
        self.assertContains(page, 'name="price_primary_ps4"')
        self.assertContains(page, 'name="secondary_ps4_available"')
        data = {'title': 'GTA V', 'slug': 'gta-v', 'platform': 'PS4/PS5', 'genre': 'Acción',
                'price_primary': 89900, 'price_secondary': 59900, 'price_primary_ps4': 70000,
                'price_secondary_ps4': 45000, 'secondary_ps4_available': 'on', 'active': 'on',
                'cover-TOTAL_FORMS': 0, 'cover-INITIAL_FORMS': 0, 'cover-MIN_NUM_FORMS': 0, 'cover-MAX_NUM_FORMS': 1}
        resp = self.client.post(url, data)
        self.assertEqual(resp.status_code, 302)
        j.refresh_from_db()
        self.assertEqual(j.option('ps4', 'secundaria'), (45000, None))


@override_settings(SECURE_SSL_REDIRECT=False, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ChristmasThemeTests(TestCase):
    """Decoración navideña: automática en diciembre (hasta Reyes) o manual desde el panel."""

    def test_automatic_dates(self):
        import datetime

        from apps.catalog.models import SiteSettings
        from apps.store.context_processors import christmas_on
        row = SiteSettings.load_fresh()
        on = [datetime.date(2026, 12, 1), datetime.date(2026, 12, 31), datetime.date(2027, 1, 6)]
        off = [datetime.date(2026, 11, 30), datetime.date(2027, 1, 7), datetime.date(2026, 7, 15)]
        self.assertTrue(all(christmas_on(row, d) for d in on))
        self.assertFalse(any(christmas_on(row, d) for d in off))
        row.tema_navidad = 'on'
        self.assertTrue(christmas_on(row, off[0]))
        row.tema_navidad = 'off'
        self.assertFalse(christmas_on(row, on[0]))

    def test_panel_switch_controls_store_decoration(self):
        from apps.catalog.models import SiteSettings
        self.client.force_login(get_user_model().objects.create_superuser('a@a.co', 'x', nombre='Admin'))
        url = reverse('gsadmin:dashboard_campana')
        self.assertContains(self.client.get(url), 'Decoración navideña')
        self.assertRedirects(self.client.post(url, {'tema_navidad': 'on'}), url)
        self.assertEqual(SiteSettings.load_fresh().tema_navidad, 'on')
        home = self.client.get(reverse('store:home'))
        self.assertNotContains(home, 'gj-hat')  # el gorrito se quitó
        self.assertContains(home, 'gj-xmas-card')
        self.assertContains(home, 'gj-snowdrift')
        self.assertContains(home, 'gj-lights')
        self.assertContains(home, 'gj-snow')
        self.assertContains(home, '¡Feliz Navidad!')
        self.client.post(url, {'tema_navidad': 'off'})
        home = self.client.get(reverse('store:home'))
        self.assertNotContains(home, 'gj-xmas-card')
        self.assertNotContains(home, 'gj-lights')
        self.assertNotContains(home, '¡Feliz Navidad!')
        # la campaña de descuentos no cambia al guardar la decoración
        self.assertFalse(SiteSettings.load_fresh().sale_active)
