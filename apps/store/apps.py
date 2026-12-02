from django.apps import AppConfig


class StoreConfig(AppConfig):
    name = 'apps.store'

    def ready(self):
        from apps.catalog import snapshot

        from .views import warm_catalog_cache
        snapshot.register_warmup(warm_catalog_cache)
