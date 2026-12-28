#!/usr/bin/env python3
"""Mi Música → Discord Rich Presence (puente para el PC con Discord).

Discord solo muestra el "status al estilo Spotify" en su cliente de
escritorio, y este solo admite conexiones locales (IPC). Como el servidor
MiMusica puede correr en otra máquina, este puente vive EN EL PC DONDE
ESTÁ DISCORD: sondea al servidor (GET /api/now-playing) y reproduce el
status en Discord — da igual si la música suena en la web o en la app
Android: cualquiera de los dos reporta al servidor y el puente lo difunde.

Uso (en el PC con Discord):
    pip install pypresence
    python discord_bridge.py --server http://IP-DEL-SERVIDOR:5000

Opciones:
    --server URL       dirección del servidor MiMusica (o env MIMUSICA_SERVER)
    --client-id ID     aplicación de Discord (o env DISCORD_CLIENT_ID;
                       por defecto la aplicación "MiMusica" del usuario)
    --interval S       cada cuántos segundos sondear (por defecto 5)
    --no-cover         no enviar portada (evita publicarla en catbox.moe)
    --dry-run          no toca Discord: imprime por pantalla lo que enviaría

La portada: Discord descarga las imágenes del status desde SUS servidores
(no desde tu PC), así que la URL privada de tu LAN nunca se vería. El puente
por eso publica cada portada en catbox.moe (gratuito, sin cuenta, permanente)
y usa esa URL pública; se cachea por portada, así cada álbum se sube una sola
vez por sesión de puente. Si la subida falla, el status funciona sin imagen.

El status se actualiza solo al cambiar de pista/pausa y con un latido de
20 s (respetando el límite de Discord). Al pausar o dejar de sonar, el
status se limpia automáticamente.
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request

try:                      # consolas de Windows: salida UTF-8 sin caracteres rotos
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DEFAULT_CLIENT_ID = "1586900904974754036"   # aplicación "MiMusica" (pública)
HEARTBEAT_S = 20.0                          # reenvío periódico (límite Discord)
ERR_LOG_EVERY_S = 60.0                      # no inundar el log con errores
BUTTON_LABEL = "Abrir en MiMusica"          # máx. 32 caracteres


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def fetch_now_playing(server: str, timeout: float) -> dict:
    req = urllib.request.Request(
        server.rstrip("/") + "/api/now-playing",
        headers={"User-Agent": "MiMusicaBridge/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def absolute_cover(server: str, cover) -> str | None:
    """Portada del servidor como URL absoluta (se descarga para subirla).

    La ruta se codifica: los ids de pista llevan espacios, acentos y guiones,
    y una URL limpia se descarga sin sustos (el servidor decodifica al recibir).
    """
    if not cover or not isinstance(cover, str):
        return None
    if cover.startswith(("http://", "https://")):
        return cover
    return server.rstrip("/") + urllib.parse.quote(cover, safe="/:?&=%")


# ---------------------------------------------------------------- portada pública
#
# Discord descarga las imágenes del Rich Presence desde SUS servidores (no desde
# tu PC), así que una URL privada de la LAN nunca se vería (lo documenta el
# propio Discord). La solución, igual que en el plugin oficial de Discord para
# Navidrome, es publicar la portada en un hosting público: usamos catbox.moe
# (gratuito, sin cuenta, permanente). Se cachea por portada en memoria, así que
# cada álbum se sube una sola vez por sesión de puente. Si la subida falla, el
# status sigue funcionando sin imagen y no se reintenta durante 5 min.

_CATBOX_URL = "https://catbox.moe/user/api.php"
_COVER_TTL_S = 7 * 86400           # catbox es permanente: basta con la caché
_COVER_FAIL_TTL_S = 5 * 60         # no reintentar subidas fallidas antes
_COVER_MAX_BYTES = 5 * 1024 * 1024
_cover_cache = {}                  # url LAN -> (url pública | None, ts)


def upload_cover(local_url: str) -> str | None:
    """Descarga la portada del servidor y la publica en catbox.moe."""
    try:
        with urllib.request.urlopen(local_url, timeout=15) as r:
            data = r.read(_COVER_MAX_BYTES + 1)
        if len(data) > _COVER_MAX_BYTES:
            return None
        ctype = "image/jpeg"
        if data[:4] == b"\x89PNG":
            ctype = "image/png"
        boundary = "----MiMusicaBridgeCover"
        body = b"".join([
            f'--{boundary}\r\nContent-Disposition: form-data; name="reqtype"\r\n\r\nfileupload\r\n'.encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="fileToUpload"; filename="cover.jpg"\r\nContent-Type: {ctype}\r\n\r\n'.encode(),
            data,
            f"\r\n--{boundary}--\r\n".encode(),
        ])
        req = urllib.request.Request(_CATBOX_URL, data=body, headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "Mozilla/5.0 (MiMusicaBridge/1.0)",
        })
        with urllib.request.urlopen(req, timeout=60) as r:
            url = r.read().decode().strip()
        if url.startswith("https://files.catbox.moe/"):
            return url
        return None
    except Exception as e:
        log(f"aviso: no se pudo publicar la portada ({e})")
        return None


def resolve_cover(server: str, cover) -> str | None:
    """URL pública de la portada (cacheada). None si no hay portada o falla."""
    abs_url = absolute_cover(server, cover)
    if not abs_url:
        return None
    hit = _cover_cache.get(abs_url)
    if hit:
        cached_url, ts = hit
        ttl = _COVER_TTL_S if cached_url else _COVER_FAIL_TTL_S
        if time.time() - ts < ttl:
            return cached_url
    pub = upload_cover(abs_url)
    if pub:
        log(f"🖼 portada publicada en {pub}")
    _cover_cache[abs_url] = (pub, time.time())
    return pub


def signature(st: dict, server: str, with_cover: bool):
    """Huella de lo que se muestra: si no cambia, no hay que reenviar."""
    return (
        st.get("id") or st.get("title"),
        st.get("title"), st.get("artist"), st.get("album"),
        st.get("source"),
        absolute_cover(server, st.get("cover")) if with_cover else None,
    )


def build_activity(st: dict, server: str, with_cover: bool) -> dict:
    pos = float(st.get("position") or 0)
    act = {
        "details": (st.get("title") or "MiMusica")[:128],
        "state": (st.get("artist") or "MiMusica")[:128],
        "start": int(time.time() - pos),          # cronómetro en vivo
        "buttons": [{"label": BUTTON_LABEL, "url": server.rstrip("/") + "/"}],
    }
    album = st.get("album")
    if album:
        act["large_text"] = album[:128]
    cover = resolve_cover(server, st.get("cover")) if with_cover else None
    if cover:
        act["large_image"] = cover
    return act


def main() -> None:
    ap = argparse.ArgumentParser(description="Puente MiMusica → Discord")
    ap.add_argument("--server", default=os.environ.get("MIMUSICA_SERVER"),
                    help="URL del servidor (env MIMUSICA_SERVER)")
    ap.add_argument("--client-id",
                    default=os.environ.get("DISCORD_CLIENT_ID", DEFAULT_CLIENT_ID),
                    help="Application ID de Discord (env DISCORD_CLIENT_ID)")
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--no-cover", action="store_true",
                    help="no enviar portada (evita subirla a catbox.moe)")
    ap.add_argument("--dry-run", action="store_true",
                    help="no toca Discord; imprime lo que enviaría")
    args = ap.parse_args()
    if not args.server:
        ap.error("hace falta --server http://IP:5000 (o la variable MIMUSICA_SERVER)")
    args.server = args.server.rstrip("/")

    try:
        from pypresence import ActivityType, Presence
    except ImportError:
        sys.exit("Falta la dependencia 'pypresence'. Instálala con:\n"
                 "    pip install pypresence")

    rpc = None
    connected = False
    showing = False            # ¿hay actividad visible en Discord?
    last_sig = None
    last_update = 0.0
    last_err = 0.0             # log de errores de servidor (throttle)
    last_discord_try = 0.0     # log de intentos de Discord (throttle)

    def ensure_discord() -> bool:
        nonlocal rpc, connected, last_discord_try
        if args.dry_run:
            return True
        if connected and rpc is not None:
            return True
        now = time.time()
        if now - last_discord_try < 30.0:
            return False                      # reintento reciente: no spamear
        last_discord_try = now
        try:
            if rpc is not None:
                try:
                    rpc.close()
                except Exception:
                    pass
            rpc = Presence(client_id=args.client_id)
            rpc.connect()
            connected = True
            log("✓ Conectado a Discord")
            return True
        except Exception as e:
            connected = False
            rpc = None
            log(f"Discord no disponible ({e.__class__.__name__}); "
                f"se reintentará cada 30 s. ¿Está abierto el cliente?")
            return False

    log(f"Puente MiMusica → Discord  (servidor: {args.server})")
    if args.dry_run:
        log("modo --dry-run: no se tocará Discord")

    try:
        while True:
            # ---- 1) leer el "sonando ahora" del servidor ------------------
            try:
                st = fetch_now_playing(args.server, min(5.0, args.interval + 3))
            except Exception as e:
                if time.time() - last_err >= ERR_LOG_EVERY_S:
                    last_err = time.time()
                    log(f"servidor inalcanzable: {e}")
                time.sleep(args.interval)
                continue

            playing = bool(st.get("playing")) and bool(st.get("title"))
            sig = signature(st, args.server, not args.no_cover) if playing else None
            changed = sig != last_sig
            due = (time.time() - last_update) >= HEARTBEAT_S

            # ---- 2) reproduciendo: actualizar el presence ------------------
            if playing:
                act = build_activity(st, args.server, not args.no_cover)
                if args.dry_run:
                    if changed or not showing:
                        log("▶ enviaría: " + json.dumps(
                            {"type": "LISTENING", **act}, ensure_ascii=False))
                        showing, last_sig = True, sig
                    time.sleep(args.interval)
                    continue
                if ensure_discord() and (changed or due or not showing):
                    try:
                        rpc.update(
                            activity_type=ActivityType.LISTENING,
                            details=act["details"],
                            state=act["state"],
                            start=act["start"],
                            large_image=act.get("large_image"),
                            large_text=act.get("large_text"),
                            buttons=act["buttons"],
                        )
                        last_update = time.time()
                        last_sig = sig
                        if not showing or changed:
                            log(f"▶ {act['details']} — {act['state']}")
                        showing = True
                    except Exception:
                        connected = False      # forzar reconexión en el próximo ciclo
                        showing = False
            # ---- 3) parado: limpiar el status -------------------------------
            elif showing:
                showing = False
                last_sig = None
                if args.dry_run:
                    log("⏸ limpiaría el status")
                elif connected and rpc is not None:
                    try:
                        rpc.clear()
                        log("⏸ status limpiado")
                    except Exception:
                        connected = False
                        rpc = None

            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass

    # ---- cierre ordenado ----------------------------------------------------
    if not args.dry_run and connected and rpc is not None:
        try:
            rpc.clear()
            rpc.close()
        except Exception:
            pass
    log("Puente terminado. ¡Hasta pronto!")


if __name__ == "__main__":
    main()