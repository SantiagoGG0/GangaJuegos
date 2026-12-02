import json
import shutil
import tempfile

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalog import snapshot
from apps.catalog.models import Juego
from apps.store import views

PLAIN_STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class CatalogPerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Juego.objects.bulk_create([
            Juego(title=f'Juego {i:03d}', slug=f'juego-{i:03d}', platform='PS5' if i % 2 else 'PS4',
                  genre='Acción/Aventura' if i % 3 else 'Deportes', price_primary=100000 + i, price_secondary=50000 + i,
                  old_price_primary=200000 if i % 5 == 0 else None)
            for i in range(120)
        ])

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.stamp = override_settings(CATALOG_STAMP_FILE=f'{self.tmp}/stamp')
        self.stamp.enable()
        snapshot.bump()

    def tearDown(self):
        self.stamp.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_catalog_renders_first_batch_only(self):
        resp = self.client.get(reverse('store:catalog'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['games']), views.CATALOG_PAGE)
        self.assertEqual(resp.context['result_count'], 120)
        self.assertIn('page=2', resp.context['more_url'])
        self.assertContains(resp, 'data-card="1"', count=views.CATALOG_PAGE)

    def test_page_param_without_js(self):
        resp = self.client.get(reverse('store:catalog'), {'page': 3})
        self.assertEqual(len(resp.context['games']), 120)
        self.assertEqual(resp.context['more_url'], '')

    def test_filters_and_sort_on_server(self):
        resp = self.client.get(reverse('store:catalog'), {'platform': 'PS5', 'sort': 'Menor precio'})
        games = resp.context['games']
        self.assertEqual(resp.context['result_count'], 60)
        self.assertTrue(all('PS5' in g['plat'] for g in games))
        self.assertEqual([g['sec_cop'] for g in games], sorted(g['sec_cop'] for g in games))
        deals = self.client.get(reverse('store:deals'))
        self.assertEqual(deals.context['result_count'], 24)

    def test_catalog_data_json(self):
        resp = self.client.get(reverse('store:catalog_data'), {'cur': 'COP', 'v': '1'})
        self.assertEqual(resp['Content-Type'], 'application/json')
        self.assertIn('max-age', resp['Cache-Control'])
        rows = json.loads(resp.content)
        self.assertEqual(len(rows), 120)
        self.assertEqual(set(rows[0]) >= {'u', 't', 'p', 'g', 'k', 'k0', 's', 'dp'}, True)

    def test_cache_is_invalidated_when_a_game_changes(self):
        self.client.get(reverse('store:catalog'))
        j = Juego.objects.get(slug='juego-001')
        j.title = 'Juego renombrado'
        j.save()
        rows = json.loads(self.client.get(reverse('store:catalog_data')).content)
        self.assertIn('Juego renombrado', [r['t'] for r in rows])
        Juego.objects.filter(slug='juego-002').update(active=False)  # .update() no dispara señales
        snapshot.bump()
        self.assertEqual(self.client.get(reverse('store:catalog')).context['result_count'], 119)

    def test_home_offer_rail_is_limited(self):
        resp = self.client.get(reverse('store:home'))
        self.assertEqual(resp.status_code, 200)
        self.assertLessEqual(len(resp.context['deals']), views.HOME_RAIL)

    def test_search_api_uses_cache(self):
        self.client.get(reverse('store:search_api'), {'q': 'juego'})
        with self.assertNumQueries(0):
            data = self.client.get(reverse('store:search_api'), {'q': 'juego 01'}).json()
        self.assertEqual(data['total'], 10)

    def test_catalog_data_is_gzipped_when_accepted(self):
        import gzip as gz
        resp = self.client.get(reverse('store:catalog_data'), HTTP_ACCEPT_ENCODING='gzip, br')
        self.assertEqual(resp['Content-Encoding'], 'gzip')
        self.assertEqual(len(json.loads(gz.decompress(resp.content))), 120)


class ReviewPrivacyTests(TestCase):
    def test_mask_handle(self):
        from apps.catalog.presentation import mask_handle
        self.assertEqual(mask_handle('diego.cst.11'), 'die•••')
        self.assertEqual(mask_handle('@luisalejandroriverachavez'), 'lui•••')
        self.assertEqual(mask_handle('ana'), 'a•••')
        self.assertEqual(mask_handle(''), 'cliente')

    @override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
    def test_home_never_shows_full_handle(self):
        from apps.catalog.models import Testimonial
        Testimonial.objects.create(name='melissa_alvarez_2', text='Muy confiables.')
        html = self.client.get(reverse('store:home')).content.decode()
        self.assertIn('@mel•••', html)
        self.assertNotIn('melissa_alvarez_2', html)

    def test_migration_rewrites_only_untouched_reviews(self):
        import importlib
        from django.apps import apps as django_apps
        from apps.catalog.models import Testimonial
        mig = importlib.import_module('apps.catalog.migrations.0016_resenas_parafraseadas')
        Testimonial.objects.create(name='davismendoza78', text=mig.REWRITES['davismendoza78'][0][0])
        Testimonial.objects.create(name='yeixon.blanco', text='Texto editado a mano en el admin.')
        mig.forwards(django_apps, None)
        self.assertEqual(Testimonial.objects.get(name='davismendoza78').text, mig.REWRITES['davismendoza78'][1])
        self.assertEqual(Testimonial.objects.get(name='yeixon.blanco').text, 'Texto editado a mano en el admin.')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class CountryPickerTests(TestCase):
    def setUp(self):
        from apps.catalog.models import Divisa
        snapshot.bump()
        for code, pais in (('COP', 'Colombia'), ('MXN', 'México'), ('USD', 'Estados Unidos')):
            Divisa.objects.create(codigo=code, tasa=1, pais=pais, bandera='')

    def test_first_visit_asks_for_country(self):
        resp = self.client.get(reverse('store:home'))
        self.assertTrue(resp.context['ask_country'])
        self.assertContains(resp, 'data-country-picker')
        self.assertContains(resp, 'data-country="MXN"')

    def test_choosing_country_sets_currency_and_cookie(self):
        resp = self.client.post(reverse('store:set_currency'), {'currency': 'MXN', 'next': '/catalogo/?platform=PS5'})
        self.assertRedirects(resp, '/catalogo/?platform=PS5', fetch_redirect_response=False)
        self.assertEqual(resp.cookies['gj_pais'].value, 'MXN')
        self.assertGreater(int(resp.cookies['gj_pais']['max-age']), 300 * 24 * 3600)
        page = self.client.get(reverse('store:home'))
        self.assertFalse(page.context['ask_country'])
        self.assertNotContains(page, 'data-country-picker')
        self.assertEqual(page.context['current_currency'], 'MXN')

    def test_cookie_restores_country_when_session_is_new(self):
        self.client.cookies['gj_pais'] = 'USD'
        page = self.client.get(reverse('store:home'))
        self.assertFalse(page.context['ask_country'])
        self.assertEqual(page.context['current_currency'], 'USD')

    def test_invalid_currency_and_external_redirect_are_ignored(self):
        resp = self.client.post(reverse('store:set_currency'), {'currency': 'XXX', 'next': 'https://evil.example/'})
        self.assertEqual(resp['Location'], '/')
        self.assertEqual(resp.cookies['gj_pais'].value, 'COP')
        from django.test import Client
        other = Client()
        other.cookies['gj_pais'] = 'XXX'  # cookie manipulada: se ignora y se vuelve a preguntar
        page = other.get(reverse('store:home'))
        self.assertTrue(page.context['ask_country'])
        self.assertEqual(page.context['current_currency'], 'COP')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class PlusPlatformTests(TestCase):
    def setUp(self):
        from apps.catalog.models import PlusPlan, TierInfo
        snapshot.bump()
        TierInfo.objects.create(tier='Essential', label='Básico', body='Juego online')
        self.ps5 = PlusPlan.objects.create(tier='Essential', platform='PS5', months=1, price=9900)

    def test_selector_always_shows_both_consoles(self):
        resp = self.client.get(reverse('store:plus'))
        self.assertEqual(resp.context['platforms'], ['PS5', 'PS4'])
        self.assertContains(resp, '?platform=PS4')
        self.assertContains(resp, '1 · Tu consola')

    def test_console_without_plans_offers_quote(self):
        resp = self.client.get(reverse('store:plus'), {'platform': 'PS4'})
        self.assertTrue(resp.context['no_plans'])
        self.assertContains(resp, 'Cotizar por WhatsApp')
        self.assertNotContains(resp, 'data-add-item="plan"')

    def test_each_console_shows_its_own_prices(self):
        from apps.catalog.models import PlusPlan
        PlusPlan.objects.create(tier='Essential', platform='PS4', months=1, price=7900)
        ps4 = self.client.get(reverse('store:plus'), {'platform': 'PS4'})
        ps5 = self.client.get(reverse('store:plus'), {'platform': 'PS5'})
        self.assertContains(ps4, '7.900')
        self.assertNotContains(ps4, '9.900')
        self.assertContains(ps5, '9.900')

    def test_cart_line_says_which_console(self):
        from apps.orders.payments import cart_lines
        line = cart_lines([{'type': 'plan', 'id': self.ps5.pk, 'qty': 1}])[0]
        self.assertIn('PS5', line['titulo'])
        self.assertIn('PS5', line['order_title'])


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class HeroFeaturedTests(TestCase):
    def _game(self, slug, featured=False):
        return Juego.objects.create(title=slug.upper(), slug=slug, platform='PS5', genre='RPG', price_primary=2000,
                                    price_secondary=1000, featured=featured)

    def _slides(self):
        snapshot.bump()
        return self.client.get(reverse('store:home')).context['slides']

    def _video(self, juego):
        from apps.catalog.models import HeroVideo
        return HeroVideo.objects.create(juego=juego, video='site/hero-videos/x.mp4')

    def test_featured_without_video_joins_the_videos(self):
        with_video = self._game('con-video', featured=True)
        self._game('sin-video', featured=True)
        self._game('normal')
        self._video(with_video)
        slides = self._slides()
        self.assertEqual([s['title'] for s in slides], ['CON-VIDEO', 'SIN-VIDEO'])  # sin repetir ni rellenar
        self.assertTrue(slides[0]['video'])
        self.assertEqual(slides[1]['video'], '')

    def test_carousel_is_capped(self):
        self._video(self._game('con-video'))
        for i in range(views.HERO_SLIDES + 3):
            self._game(f'destacado-{i}', featured=True)
        self.assertEqual(len(self._slides()), views.HERO_SLIDES)

    def test_inactive_featured_is_not_shown(self):
        self._video(self._game('con-video'))
        oculto = self._game('oculto', featured=True)
        Juego.objects.filter(pk=oculto.pk).update(active=False)
        self.assertEqual([s['title'] for s in self._slides()], ['CON-VIDEO'])

    def test_without_videos_still_fills_three_slides(self):
        self._game('destacado', featured=True)
        self._game('otro-1')
        self._game('otro-2')
        slides = self._slides()
        self.assertEqual(len(slides), 3)
        self.assertEqual(slides[0]['title'], 'DESTACADO')

    def test_featured_section_lists_all_featured(self):
        with_video = self._game('con-video', featured=True)
        self._game('sin-video', featured=True)
        self._game('normal')
        self._video(with_video)
        snapshot.bump()
        resp = self.client.get(reverse('store:home'))
        self.assertEqual([g['title'] for g in resp.context['featured']], ['CON-VIDEO', 'SIN-VIDEO'])
        self.assertContains(resp, '>Destacados</h2>')

    def test_no_featured_section_when_none(self):
        self._game('normal')
        snapshot.bump()
        self.assertNotContains(self.client.get(reverse('store:home')), '>Destacados</h2>')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class LaunchBannerTests(TestCase):
    def setUp(self):
        from apps.catalog.models import SiteSettings
        self.juego = Juego.objects.create(title='Grand Theft Auto VI', slug='grand-theft-auto-vi', platform='PS5',
                                          genre='Acción', price_primary=179900, price_secondary=129900)
        self.row = SiteSettings.load_fresh()

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self.row, k, v)
        self.row.save()  # invalida la caché (señal)
        return self.client.get(reverse('store:home'))

    def test_banner_with_countdown_links_to_game(self):
        import datetime
        from django.utils import timezone
        resp = self._set(launch_active=True, launch_juego=self.juego, launch_title='GTA VI',
                         launch_at=timezone.now() + datetime.timedelta(days=8, hours=3))
        launch = resp.context['launch']
        self.assertFalse(launch['released'])
        self.assertEqual(launch['parts'][0][0], 8)
        self.assertContains(resp, 'data-launch-count')
        self.assertContains(resp, 'href="/juego/grand-theft-auto-vi/" class="gj-launch"')

    def test_after_release_says_available(self):
        import datetime
        from django.utils import timezone
        resp = self._set(launch_active=True, launch_juego=self.juego, launch_at=timezone.now() - datetime.timedelta(hours=1))
        self.assertTrue(resp.context['launch']['released'])
        self.assertContains(resp, '¡Ya disponible!')

    def test_hidden_when_inactive_or_game_hidden(self):
        import datetime
        from django.utils import timezone
        at = timezone.now() + datetime.timedelta(days=2)
        self.assertIsNone(self._set(launch_active=False, launch_juego=self.juego, launch_at=at).context['launch'])
        Juego.objects.filter(pk=self.juego.pk).update(active=False)
        self.assertIsNone(self._set(launch_active=True).context['launch'])

    def test_survives_catalog_reload(self):
        """Borrar todo y volver a cargar el catálogo cambia el id del juego: el banner lo reencuentra por slug."""
        import datetime
        from django.utils import timezone
        self._set(launch_active=True, launch_juego=self.juego, launch_slug=self.juego.slug,
                  launch_at=timezone.now() + datetime.timedelta(days=3))
        self.juego.delete()  # launch_juego queda en NULL (SET_NULL)
        Juego.objects.create(title='Grand Theft Auto VI', slug='grand-theft-auto-vi', platform='PS5',
                             genre='Acción', price_primary=179900, price_secondary=129900)
        self.row.refresh_from_db()
        self.assertIsNone(self.row.launch_juego_id)
        resp = self._set()
        self.assertIsNotNone(resp.context['launch'])
        self.assertContains(resp, 'href="/juego/grand-theft-auto-vi/" class="gj-launch"')

    def test_migration_sets_gta6(self):
        import importlib
        from django.apps import apps as django_apps
        mig = importlib.import_module('apps.catalog.migrations.0019_banner_gta6')
        mig.forwards(django_apps, None)
        self.row.refresh_from_db()
        self.assertTrue(self.row.launch_active)
        self.assertEqual(self.row.launch_juego_id, self.juego.pk)
        self.assertEqual(self.row.launch_at, mig.LAUNCH_AT)


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class SaleCampaignTests(TestCase):
    def setUp(self):
        from apps.catalog.models import SiteSettings
        Juego.objects.create(title='Juego Rebajado', slug='rebajado', platform='PS5', genre='Acción',
                             price_primary=30000, old_price_primary=100000, price_secondary=15000)
        self.row = SiteSettings.load_fresh()

    def _set(self, url='store:home', **kw):
        for k, v in kw.items():
            setattr(self.row, k, v)
        self.row.save()
        return self.client.get(reverse(url))

    def test_banner_marquee_and_titles(self):
        import datetime
        from django.utils import timezone
        resp = self._set(sale_active=True, sale_title='Black Friday', sale_ends_at=timezone.now() + datetime.timedelta(days=2, hours=1))
        sale = resp.context['sale']
        self.assertEqual((sale['title_a'], sale['title_b'], sale['max_disc']), ('Black', 'Friday', 70))
        self.assertEqual(sale['parts'][0][0], 2)
        self.assertContains(resp, 'class="gj-sale"')
        self.assertContains(resp, 'Black Friday · hasta -70%')  # cinta superior
        self.assertContains(resp, 'Ofertas Black Friday')
        self.assertContains(self.client.get(reverse('store:deals')), 'Ofertas Black Friday')

    def test_hidden_when_inactive_or_ended(self):
        import datetime
        from django.utils import timezone
        self.assertIsNone(self._set(sale_active=False, sale_ends_at=timezone.now() + datetime.timedelta(days=1)).context['sale'])
        resp = self._set(sale_active=True, sale_ends_at=timezone.now() - datetime.timedelta(minutes=1))
        self.assertIsNone(resp.context['sale'])
        self.assertNotContains(resp, 'gj-sale')
        self.assertContains(resp, 'Ofertas de la semana')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class ConsoleSelectorTests(TestCase):
    """Selector de consola: PS4 y PS4/PS5 lo llevan; solo PS5, no."""

    def setUp(self):
        self.dual = Juego.objects.create(
            title='GTA V', slug='gta-v', platform='PS4/PS5', genre='Acción',
            price_primary=89900, price_secondary=59900, old_price_primary=119900,
            price_primary_ps4=74900, price_secondary_ps4=49900, secondary_ps4_available=False)
        self.ps4 = Juego.objects.create(
            title='TLOU', slug='tlou', platform='PS4', genre='Aventura',
            price_primary=59900, price_secondary=39900, price_primary_ps4=54900, price_secondary_ps4=34900,
            secondary_ps4_available=True)
        self.ps5 = Juego.objects.create(title='Solo5', slug='solo5', platform='PS5', genre='RPG',
                                        price_primary=150000, price_secondary=95000, price_primary_ps4=1)

    def test_model_options(self):
        self.assertEqual(self.dual.consoles, ('ps5', 'ps4'))
        self.assertEqual(self.ps4.consoles, ('ps5', 'ps4'))
        self.assertEqual(self.ps5.consoles, ('ps5',))
        self.assertEqual(self.dual.option('ps4', 'secundaria'), (None, None))  # agotada por defecto
        self.assertEqual(self.ps4.option('ps4', 'secundaria'), (34900, None))
        self.assertEqual(self.ps5.option('ps4', 'primaria'), (150000, None))  # PS4 se ignora en solo PS5
        self.assertEqual(self.dual.default_console, 'ps5')
        self.assertEqual(self.dual.discount_percent, 25)

    def test_card_has_selector_only_for_ps4_games(self):
        resp = self.client.get(reverse('store:catalog'))
        html = resp.content.decode()
        self.assertIn('data-cons-card="/juego/gta-v/"', html)
        self.assertIn('data-cons-card="/juego/tlou/"', html)
        self.assertNotIn('data-cons-card="/juego/solo5/"', html)
        self.assertIn('Agotada', html)  # secundaria PS4 de GTA V

    def test_catalog_json_has_prices_per_console(self):
        rows = json.loads(self.client.get(reverse('store:catalog_data'), {'cur': 'COP'}).content)
        gta = next(r for r in rows if r['u'] == '/juego/gta-v/')
        self.assertEqual([c[0] for c in gta['k']], ['ps5', 'ps4'])
        self.assertEqual(gta['k'][1][3], 'Agotada')
        self.assertEqual(gta['k'][1][5], 0)
        solo = next(r for r in rows if r['u'] == '/juego/solo5/')
        self.assertEqual(len(solo['k']), 1)

    def test_detail_default_ps5_and_shared_link_keeps_ps4(self):
        resp = self.client.get(reverse('store:detail', args=['gta-v']))
        self.assertEqual(resp.context['console'], 'ps5')
        self.assertContains(resp, '1 · Elige tu consola')
        self.assertContains(resp, '$ 89.900')
        resp = self.client.get(reverse('store:detail', args=['gta-v']) + '?consola=ps4')
        self.assertEqual(resp.context['console'], 'ps4')
        self.assertEqual(resp.context['sel_price'], '$ 74.900 COP')
        sec = next(a for a in resp.context['accounts'] if a['id'] == 'secundaria')
        self.assertEqual((sec['price'], sec['ok']), ('Agotada', False))
        solo = self.client.get(reverse('store:detail', args=['solo5']) + '?consola=ps4')
        self.assertEqual(solo.context['console'], 'ps5')
        self.assertNotContains(solo, 'Elige tu consola')

    def test_other_currencies_use_the_chosen_console_price(self):
        from apps.catalog.models import Divisa
        Divisa.objects.update_or_create(codigo='USD', defaults={'pais': 'Estados Unidos', 'tasa': 4000})
        s = self.client.session
        s['currency'] = 'USD'
        s.save()
        resp = self.client.get(reverse('store:detail', args=['gta-v']) + '?consola=ps4')
        self.assertEqual(resp.context['sel_price'], '$ 18,73 USD')  # 74.900 / 4.000

    def test_cart_whatsapp_and_sold_out(self):
        add = reverse('orders:cart_add')
        r = self.client.post(add, {'type': 'juego', 'id': self.dual.pk, 'acc': 'secundaria', 'cons': 'ps4'},
                             HTTP_X_REQUESTED_WITH='fetch')
        self.assertEqual(r.status_code, 409)  # secundaria PS4 agotada
        self.client.post(add, {'type': 'juego', 'id': self.dual.pk, 'acc': 'primaria', 'cons': 'ps4'})
        self.client.post(add, {'type': 'juego', 'id': self.dual.pk, 'acc': 'primaria'})  # sin consola = PS5
        self.client.post(add, {'type': 'juego', 'id': self.ps5.pk, 'acc': 'primaria', 'cons': 'ps4'})
        cart = self.client.get(reverse('store:cart'))
        subs = [i['sub'] for i in cart.context['items']]
        self.assertEqual(subs, ['PS4 · Cuenta primaria', 'PS5 · Cuenta primaria', 'PS5 · Cuenta primaria'])
        self.assertEqual([i['price'] for i in cart.context['items']], ['$ 74.900 COP', '$ 89.900 COP', '$ 150.000 COP'])
        self.assertEqual(cart.context['items'][0]['url'], '/juego/gta-v/?consola=ps4')
        from urllib.parse import unquote
        wa = unquote(next(m['action'] for m in cart.context['methods'] if m['id'] == 'wa'))
        self.assertIn('GTA V (PS4 · Cuenta primaria)', wa)

    def test_order_item_title_includes_console(self):
        from apps.orders.payments import cart_lines
        lines = cart_lines([{'type': 'juego', 'id': self.dual.pk, 'qty': 1, 'acc': 'primaria', 'cons': 'ps4'}])
        self.assertEqual(lines[0]['order_title'], 'GTA V (PS4)')
        self.assertEqual(lines[0]['precio_cop'], 74900)

    def test_platform_filter_still_works(self):
        rows = json.loads(self.client.get(reverse('store:catalog_data'), {'cur': 'COP'}).content)
        self.assertEqual(sorted(r['t'] for r in rows if 'PS4' in r['p']), ['GTA V', 'TLOU'])
        resp = self.client.get(reverse('store:catalog'), {'platform': 'PS5'})
        self.assertEqual(resp.context['result_count'], 2)

    def test_migration_copies_ps5_prices_to_ps4(self):
        import importlib
        from django.apps import apps as django_apps
        mig = importlib.import_module('apps.catalog.migrations.0022_precios_por_consola')
        j = Juego.objects.create(title='Viejo', slug='viejo', platform='PS4/PS5', genre='A',
                                 price_primary=100, price_secondary=50, old_price_primary=120)
        mig.copy_ps5_to_ps4(django_apps, None)
        j.refresh_from_db()
        self.assertEqual((j.price_primary_ps4, j.price_secondary_ps4, j.old_price_primary_ps4), (100, 50, 120))
        self.assertFalse(j.secondary_ps4_available)
        self.assertEqual((j.price_primary, j.price_secondary), (100, 50))


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class CouponRequiresAccountTests(TestCase):
    """Cualquier cupón se canjea solo con la sesión iniciada."""

    def setUp(self):
        from apps.catalog.models import Cupon
        Cupon.objects.create(code='BIENVENIDO5', tipo='porcentaje', valor=5)
        self.juego = Juego.objects.create(title='Juego', slug='juego', platform='PS5', genre='Acción',
                                          price_primary=100000, price_secondary=60000)
        self.client.post(reverse('orders:cart_add'), {'type': 'juego', 'id': self.juego.pk, 'acc': 'primaria'})

    def test_anonymous_is_sent_to_create_account_and_gets_no_discount(self):
        resp = self.client.post(reverse('orders:apply_coupon'), {'code': 'bienvenido5'})
        self.assertRedirects(resp, reverse('store:auth') + '?tab=signup&next=' + reverse('store:cart'),
                             fetch_redirect_response=False)
        auth = self.client.get(resp['Location'])
        self.assertContains(auth, 'Para usar el cupón')
        cart = self.client.get(reverse('store:cart'))
        self.assertEqual(cart.context['total'], '$ 100.000 COP')
        self.assertContains(cart, 'crea tu cuenta')

    def test_coupon_applies_after_signing_up(self):
        from django.contrib.auth import get_user_model
        self.client.post(reverse('orders:apply_coupon'), {'code': 'BIENVENIDO5'})
        user = get_user_model().objects.create_user('c@c.co', 'secreto123', nombre='Cliente')
        self.client.force_login(user)
        cart = self.client.get(reverse('store:cart'))
        self.assertEqual(cart.context['total'], '$ 95.000 COP')  # 5 %

    def test_logged_in_user_can_apply_any_coupon(self):
        from django.contrib.auth import get_user_model
        from apps.catalog.models import Cupon
        Cupon.objects.create(code='PSPLUS15', tipo='porcentaje', valor=15)
        self.client.force_login(get_user_model().objects.create_user('d@d.co', 'secreto123', nombre='D'))
        resp = self.client.post(reverse('orders:apply_coupon'), {'code': 'PSPLUS15'})
        self.assertRedirects(resp, reverse('store:cart'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('store:cart')).context['total'], '$ 85.000 COP')

    def test_migration_switches_welcome_coupon_to_5_percent(self):
        import importlib
        from decimal import Decimal
        from django.apps import apps as django_apps
        from apps.catalog.models import Cupon, SiteSettings
        Cupon.objects.filter(code='BIENVENIDO5').delete()
        Cupon.objects.create(code='BIENVENIDO10', tipo='porcentaje', valor=10, usos_actuales=184, usos_max=500)
        row = SiteSettings.load_fresh()
        row.promo_coupon = 'BIENVENIDO10'
        row.save()
        importlib.import_module('apps.catalog.migrations.0023_cupon_bienvenida_5').forwards(django_apps, None)
        new = Cupon.objects.get(code='BIENVENIDO5')
        self.assertEqual((new.tipo, new.valor, new.usos_actuales, new.activo), ('porcentaje', Decimal('5.00'), 0, True))
        self.assertFalse(Cupon.objects.get(code='BIENVENIDO10').activo)
        self.assertEqual(SiteSettings.load_fresh().promo_coupon, 'BIENVENIDO5')


class MoneyFormatTests(TestCase):
    """Todo precio lleva el código de la moneda junto al número."""

    def test_every_currency_shows_its_code(self):
        from decimal import Decimal

        from apps.catalog.models import Divisa
        from apps.catalog.pricing import money, money_sum
        for code, tasa in (('USD', 4000), ('USDEC', 4000), ('MXN', 200), ('ARS', 4), ('PEN', 1000),
                           ('CLP', 4), ('PYG', Decimal('0.5')), ('VES', 300)):
            Divisa.objects.update_or_create(codigo=code, defaults={'pais': code, 'tasa': tasa})
        self.assertEqual(money(79900), '$ 79.900 COP')
        self.assertEqual(money(93000, 'USD'), '$ 23,25 USD')
        self.assertEqual(money(93000, 'USDEC'), '$ 23,25 USD')  # Ecuador paga en dólares
        self.assertEqual(money(93000, 'MXN'), '$ 465 MXN')
        self.assertEqual(money(93000, 'ARS'), '$ 23.250 ARS')
        self.assertEqual(money(93000, 'PEN'), 'S/ 93,00 PEN')
        self.assertEqual(money(93000, 'CLP'), '$ 23.250 CLP')
        self.assertEqual(money(93000, 'PYG'), 'Gs 186.000 PYG')
        self.assertTrue(money(93000, 'VES').endswith(' VES'))
        self.assertTrue(money_sum([93000, 1000], 'VES').endswith(' VES'))
        self.assertEqual(money(0), 'Gratis')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class CatalogCountsTests(TestCase):
    """Cantidad de juegos y de ofertas: una sola fuente para todas las páginas."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.stamp = override_settings(CATALOG_STAMP_FILE=f'{self.tmp}/stamp')
        self.stamp.enable()
        for i in range(7):
            Juego.objects.create(title=f'Juego {i}', slug=f'j{i}', platform='PS5' if i % 2 else 'PS4', genre='Acción',
                                 price_primary=100000, price_secondary=60000,
                                 old_price_primary=150000 if i < 3 else None)
        Juego.objects.create(title='Oculto', slug='oculto', platform='PS5', genre='Acción', price_primary=1, active=False)
        snapshot.bump()

    def tearDown(self):
        self.stamp.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_home_meta_catalog_and_deals_agree(self):
        import re
        self.assertEqual(snapshot.counts(), {'games': 7, 'deals': 3, 'PS5': 3, 'PS4': 4})
        home = self.client.get(reverse('store:home'))
        self.assertEqual(home.context['stats'][0]['n'], '7')
        meta = re.search(r'<meta name="description" content="([^"]*)"', home.content.decode()).group(1)
        self.assertTrue(meta.startswith('7 juegos de PS4 y PS5'), meta)
        self.assertEqual([p['count'] for p in home.context['mega_plats']], ['3 juegos', '4 juegos'])
        self.assertEqual(self.client.get(reverse('store:catalog')).context['result_count'], 7)
        self.assertEqual(self.client.get(reverse('store:deals')).context['result_count'], 3)
        # el número sigue al catálogo real
        Juego.objects.filter(slug='j6').update(active=False)
        snapshot.bump()
        self.assertContains(self.client.get(reverse('store:catalog')), 'content="6 juegos de PS4 y PS5')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False)
class BusinessHoursTests(TestCase):
    """El horario (10:00–20:00 de Colombia) se muestra en la hora del país elegido."""

    def test_conversion_per_country(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from apps.store.hours import business_hours
        dec = datetime(2026, 12, 2, 12, tzinfo=ZoneInfo('America/Bogota'))
        jul = datetime(2026, 7, 2, 12, tzinfo=ZoneInfo('America/Bogota'))
        self.assertEqual(business_hours('COP', dec), '10:00 a 20:00, hora de Colombia')
        self.assertEqual(business_hours('VES', dec), '11:00 a 21:00, hora de Venezuela')
        self.assertEqual(business_hours('MXN', dec), '09:00 a 19:00, hora del centro de México')
        self.assertEqual(business_hours('ARS', dec), '12:00 a 22:00, hora de Argentina')
        self.assertEqual(business_hours('PEN', dec), '10:00 a 20:00, hora de Perú')
        self.assertEqual(business_hours('USDEC', dec), '10:00 a 20:00, hora de Ecuador')
        # cambio de horario de verano según la fecha
        self.assertEqual(business_hours('USD', dec), '10:00 a 20:00, hora del este de EE. UU.')
        self.assertEqual(business_hours('USD', jul), '11:00 a 21:00, hora del este de EE. UU.')
        self.assertEqual(business_hours('CLP', dec), '12:00 a 22:00, hora de Chile')
        self.assertEqual(business_hours('CLP', jul), '11:00 a 21:00, hora de Chile')
        self.assertEqual(business_hours('XXX', dec), '10:00 a 20:00, hora de Colombia')

    def test_pages_show_hours_of_selected_country(self):
        from apps.catalog.models import Divisa
        from apps.store.hours import business_hours
        Divisa.objects.update_or_create(codigo='COP', defaults={'pais': 'Colombia', 'tasa': 1})
        Divisa.objects.update_or_create(codigo='VES', defaults={'pais': 'Venezuela', 'tasa': 300})
        Divisa.objects.update_or_create(codigo='USD', defaults={'pais': 'Estados Unidos', 'tasa': 4000})
        home = self.client.get(reverse('store:home'))
        self.assertContains(home, 'Atención de <span data-hours="1">10:00 a 20:00, hora de Colombia</span>')
        self.assertNotContains(home, '10 a 20 h')
        self.client.post(reverse('store:set_currency'), {'currency': 'VES'})
        venezuela = '11:00 a 21:00, hora de Venezuela'
        self.assertContains(self.client.get(reverse('store:home')), venezuela)
        help_page = self.client.get(reverse('store:help'))
        self.assertContains(help_page, f'en horario de {venezuela}, todos los días')
        self.assertContains(help_page, f'<span data-hours="1">{venezuela}</span>', count=2)
        self.client.post(reverse('store:set_currency'), {'currency': 'USD'})
        self.assertContains(self.client.get(reverse('store:help')), business_hours('USD'))


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False, HERO_VIDEO_AUTOCONVERT=False)
class HeroVideoTests(TestCase):
    """Videos del hero: versiones optimizadas, carátula mientras carga y videos sin juego."""

    def setUp(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.tmp = tempfile.mkdtemp()
        self.settings_ctx = override_settings(MEDIA_ROOT=self.tmp, CATALOG_STAMP_FILE=f'{self.tmp}/stamp')
        self.settings_ctx.enable()
        self.juego = Juego.objects.create(title='Juego Video', slug='juego-video', platform='PS5', genre='Acción',
                                          price_primary=100000, price_secondary=60000)
        self.file = lambda name='trailer.mp4': SimpleUploadedFile(name, b'fake-video', content_type='video/mp4')
        snapshot.bump()

    def tearDown(self):
        self.settings_ctx.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_ffmpeg(self, calls):
        def run(args, **kw):
            import subprocess
            calls.append(args)
            with open(args[-1], 'wb') as fh:
                fh.write(b'optimizado')
            return subprocess.CompletedProcess(args, 0, '', '')
        return run

    def test_upload_schedules_conversion_and_generates_both_versions(self):
        import os
        from unittest import mock

        from apps.catalog import hero_video
        from apps.catalog.models import HeroVideo
        with mock.patch('apps.catalog.hero_video.schedule') as sched, self.captureOnCommitCallbacks(execute=True):
            hv = HeroVideo.objects.create(juego=self.juego, video=self.file())
        sched.assert_called_once_with(hv.pk)
        self.assertEqual(hv.estado, 'pendiente')
        calls = []
        with mock.patch('apps.catalog.hero_video.ffmpeg_bin', return_value='ffmpeg'), \
                mock.patch('apps.catalog.hero_video.subprocess.run', side_effect=self._fake_ffmpeg(calls)):
            self.assertTrue(hero_video.transcode(hv))
        hv.refresh_from_db()
        self.assertEqual(hv.estado, 'listo')
        self.assertTrue(hv.video_hd.name.endswith('-720.mp4') and hv.video_movil.name.endswith('-movil.mp4'))
        hd, movil = calls
        for args in calls:
            self.assertIn('-an', args)  # sin audio
            self.assertIn('+faststart', args)
        self.assertIn('min(720,ih)', ' '.join(hd))
        self.assertIn('min(480,ih)', ' '.join(movil))
        # el home usa cada versión según el dispositivo
        slide = self.client.get(reverse('store:home')).context['slides'][0]
        self.assertEqual((slide['video'], slide['video_m']), (hv.video_hd.url, hv.video_movil.url))
        self.assertEqual(slide['title'], 'Juego Video')
        # guardar sin tocar el video no vuelve a convertir
        with mock.patch('apps.catalog.hero_video.schedule') as sched, self.captureOnCommitCallbacks(execute=True):
            hv.order = 3
            hv.save()
        sched.assert_not_called()
        hv.refresh_from_db()
        self.assertEqual(hv.estado, 'listo')
        # cambiar el video borra las versiones viejas y convierte de nuevo
        old_hd = hv.video_hd.path
        with mock.patch('apps.catalog.hero_video.schedule') as sched, self.captureOnCommitCallbacks(execute=True):
            hv.video = self.file('nuevo.mp4')
            hv.save()
        sched.assert_called_once_with(hv.pk)
        hv.refresh_from_db()
        self.assertEqual((hv.estado, hv.video_hd.name), ('pendiente', ''))
        self.assertFalse(os.path.exists(old_hd))

    def test_home_markup_defers_video_over_cover(self):
        from apps.catalog.models import HeroVideo
        HeroVideo.objects.create(juego=self.juego, video=self.file())
        html = self.client.get(reverse('store:home')).content.decode()
        media = html.split('data-hero-media="1"')[1].split('data-hero-disc')[0]
        self.assertIn('class="gj-hero-video" data-src="/media/site/hero-videos/juego-video.mp4"', media)
        self.assertIn('preload="none"', media)
        self.assertNotIn('autoplay', media)
        self.assertNotIn(' src=', media)

    def test_failed_conversion_shows_only_the_image(self):
        import subprocess
        from unittest import mock

        from apps.catalog import hero_video
        from apps.catalog.models import HeroVideo
        hv = HeroVideo.objects.create(juego=self.juego, video=self.file())
        with mock.patch('apps.catalog.hero_video.ffmpeg_bin', return_value='ffmpeg'), \
                mock.patch('apps.catalog.hero_video.subprocess.run',
                           return_value=subprocess.CompletedProcess([], 1, '', 'Invalid data found when processing input')):
            self.assertFalse(hero_video.transcode(hv))
        hv.refresh_from_db()
        self.assertEqual((hv.estado, hv.estado_detalle), ('error', 'Invalid data found when processing input'))
        slide = self.client.get(reverse('store:home')).context['slides'][0]
        self.assertEqual(slide['video'], '')

    def test_video_without_game_uses_chosen_image(self):
        from django.core.exceptions import ValidationError
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.catalog.models import HeroVideo
        hv = HeroVideo(video=self.file('promo.mp4'), titulo='Black Friday')
        with self.assertRaises(ValidationError):
            hv.full_clean()
        gif = (b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,'
               b'\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;')
        hv.poster = SimpleUploadedFile('portada.gif', gif, content_type='image/gif')
        hv.full_clean()
        hv.save()
        self.assertTrue(hv.video.name.startswith('site/hero-videos/black-friday'))
        slide = self.client.get(reverse('store:home')).context['slides'][0]
        self.assertEqual((slide['title'], slide['image'], slide['from']), ('Black Friday', hv.poster.url, ''))
        self.assertEqual(slide['url'], reverse('store:catalog'))
        self.assertEqual(str(hv), 'Video: Black Friday')

    def test_command_converts_pending_videos(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import call_command

        from apps.catalog.models import HeroVideo
        hv = HeroVideo.objects.create(juego=self.juego, video=self.file())
        with mock.patch('apps.catalog.hero_video.ffmpeg_bin', return_value='ffmpeg'), \
                mock.patch('apps.catalog.hero_video.subprocess.run', side_effect=self._fake_ffmpeg([])):
            call_command('convertir_videos_hero', stdout=StringIO())
        hv.refresh_from_db()
        self.assertEqual(hv.estado, 'listo')


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_SSL_REDIRECT=False, CATALOG_WARMUP_DELAY=0)
class CatalogWarmupTests(TestCase):
    """Al rehacer la caché se preparan todas las divisas: cambiar de país no espera."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.stamp = override_settings(CATALOG_STAMP_FILE=f'{self.tmp}/stamp')
        self.stamp.enable()
        from apps.catalog.models import Divisa
        for code in ('COP', 'VES', 'MXN'):
            Divisa.objects.update_or_create(codigo=code, defaults={'pais': code, 'tasa': 300})
        Juego.objects.create(title='Juego', slug='juego', platform='PS5', genre='Acción', price_primary=100000)
        snapshot.bump()

    def tearDown(self):
        self.stamp.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_warmup_prepares_every_currency(self):
        snapshot.version()  # reconstruye (sin hilo: CATALOG_WARMUP está apagado en pruebas)
        snapshot._run_warmups(snapshot._state['stamp'])
        keys = set(snapshot._state['data'])
        for code in ('COP', 'VES', 'MXN'):
            self.assertIn(('shaped', code), keys)
            self.assertIn(('menu', code), keys)
            self.assertIn(('catalog_json_gz', code), keys)
        # la respuesta del JSON sale de lo ya preparado
        resp = self.client.get(reverse('store:catalog_data'), {'cur': 'VES'}, HTTP_ACCEPT_ENCODING='gzip')
        self.assertEqual(resp.content, snapshot._state['data'][('catalog_json_gz', 'VES')])

    def test_warmup_stops_if_catalog_changed(self):
        snapshot.version()
        old = snapshot._state['stamp']
        snapshot.bump()
        snapshot.version()
        snapshot._state['data'].clear()
        snapshot._run_warmups(old)
        self.assertNotIn(('shaped', 'VES'), snapshot._state['data'])
