"""Versiones optimizadas de los videos del hero.

Al subir un video al panel se generan con ffmpeg dos versiones sin audio:
una 720p para computador y otra más liviana (480p) para celular. La
conversión corre en segundo plano con el comando `convertir_videos_hero`
para no hacer esperar al formulario del panel (ni chocar con el timeout de
gunicorn). Mientras tanto, y si algo falla, el home muestra la carátula.
"""
import logging
import os
import shutil
import subprocess
import sys
import tempfile

from django.conf import settings
from django.core.files import File

log = logging.getLogger(__name__)

# nombre → (alto máximo, CRF, tope de bitrate)
PROFILES = {
    'hd': (720, 26, '2500k'),
    'movil': (480, 30, '900k'),
}


def ffmpeg_bin():
    return getattr(settings, 'FFMPEG_BIN', None) or shutil.which('ffmpeg')


def ffmpeg_args(src, dst, height, crf, maxrate):
    """Comando ffmpeg: H.264 sin audio, a lo sumo `height` de alto (nunca
    agranda), máximo 30 cuadros por segundo y `faststart` para que el
    navegador empiece a reproducir antes de descargarlo todo."""
    bufsize = f'{int(maxrate[:-1]) * 2}k'
    return [
        ffmpeg_bin() or 'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-i', src,
        '-an', '-sn', '-dn', '-map_metadata', '-1',
        '-vf', f"scale=-2:'trunc(min({height},ih)/2)*2':flags=lanczos,format=yuv420p",
        '-fpsmax', '30',
        '-c:v', 'libx264', '-preset', 'medium', '-crf', str(crf), '-maxrate', maxrate, '-bufsize', bufsize,
        '-profile:v', 'high', '-movflags', '+faststart', dst,
    ]


def transcode(hv):
    """Genera las dos versiones de un HeroVideo y las guarda. Devuelve True
    si quedó listo."""
    from .models import HeroVideo

    if not hv.video:
        return False
    if not ffmpeg_bin():
        HeroVideo.objects.filter(pk=hv.pk).update(estado='error', estado_detalle='ffmpeg no está instalado en el servidor.')
        from . import snapshot
        snapshot.bump()
        return False
    original = hv.video.name
    base = os.path.splitext(os.path.basename(original))[0]
    tmp = tempfile.mkdtemp(prefix='gj-hero-')
    try:
        src = os.path.join(tmp, 'original' + os.path.splitext(hv.video.name)[1])
        with hv.video.open('rb') as fh, open(src, 'wb') as out:
            shutil.copyfileobj(fh, out)
        outputs = {}
        for name, (height, crf, maxrate) in PROFILES.items():
            dst = os.path.join(tmp, f'{name}.mp4')
            proc = subprocess.run(ffmpeg_args(src, dst, height, crf, maxrate), capture_output=True, text=True, timeout=1800)
            if proc.returncode or not os.path.exists(dst) or not os.path.getsize(dst):
                lines = (proc.stderr or '').strip().splitlines()
                raise RuntimeError((lines[-1] if lines else 'ffmpeg no generó el archivo')[:280])
            outputs[name] = dst
        hv.refresh_from_db()
        if hv.video.name != original:  # lo reemplazaron mientras convertía: ese tiene su propia conversión
            return False
        with open(outputs['hd'], 'rb') as fh:
            hv.video_hd.save(f'{base}-720.mp4', File(fh), save=False)
        with open(outputs['movil'], 'rb') as fh:
            hv.video_movil.save(f'{base}-movil.mp4', File(fh), save=False)
        hv.estado, hv.estado_detalle = 'listo', ''
        hv.save(update_fields=['video_hd', 'video_movil', 'estado', 'estado_detalle'])
        return True
    except Exception as exc:  # noqa: BLE001 — se informa en el panel
        log.exception('No se pudo convertir el video del hero %s', hv.pk)
        HeroVideo.objects.filter(pk=hv.pk).update(estado='error', estado_detalle=str(exc)[:300])
        from . import snapshot
        snapshot.bump()
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def schedule(pk):
    """Lanza la conversión en un proceso aparte (no bloquea el request)."""
    if not getattr(settings, 'HERO_VIDEO_AUTOCONVERT', True):
        return
    manage = os.path.join(settings.BASE_DIR, 'manage.py')
    cmd = [sys.executable, manage, 'convertir_videos_hero', '--id', str(pk)]
    if os.name == 'posix' and shutil.which('nice'):
        cmd = ['nice', '-n', '15'] + cmd
    try:
        subprocess.Popen(cmd, cwd=settings.BASE_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        log.exception('No se pudo lanzar la conversión del video del hero %s', pk)
