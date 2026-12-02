"""Genera las versiones optimizadas (720p y celular, sin audio) de los videos
del hero. Sin argumentos convierte los que todavía no están listos; con
`--id` uno solo; con `--todos` vuelve a convertirlos todos."""
import os

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.catalog.hero_video import transcode
from apps.catalog.models import HeroVideo


class Command(BaseCommand):
    help = 'Convierte los videos del hero a 720p y a una versión liviana para celular, sin audio.'

    def add_arguments(self, parser):
        parser.add_argument('--id', type=int, help='Solo este video')
        parser.add_argument('--todos', action='store_true', help='Reconvertir también los que ya están listos')

    def handle(self, *args, **opts):
        # Un ffmpeg a la vez: el servidor tiene un solo núcleo. Si ya hay una
        # conversión corriendo, esta espera su turno.
        lock = None
        try:
            import fcntl
            lock = open(os.path.join(settings.BASE_DIR, '.hero_video.lock'), 'w')
            fcntl.flock(lock, fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        try:
            qs = HeroVideo.objects.exclude(video='')
            if opts['id']:
                qs = qs.filter(pk=opts['id'])
            elif not opts['todos']:
                qs = qs.exclude(estado='listo')
            done = 0
            for hv in qs.order_by('order', 'id'):
                self.stdout.write(f'Convirtiendo {hv} …')
                ok = transcode(hv)
                hv.refresh_from_db()
                self.stdout.write(f"  {'listo' if ok else 'error: ' + hv.estado_detalle}")
                done += ok
            self.stdout.write(self.style.SUCCESS(f'{done} video(s) convertidos.'))
        finally:
            if lock:
                lock.close()
