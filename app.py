#!/usr/bin/env python3
"""Mi Música — servidor MP3 de altísimo rendimiento, SIN dependencias.

Solo biblioteca estándar de Python:
  * HTTP/1.1 con keep-alive y threads daemon
  * Streaming con sendfile() (copia cero, CPU ~0)
  * Caché persistente de metadatos (.cache/library.json): arranque instantáneo
  * ETag / 304 / gzip para estáticos, JSON y portadas

API idéntica a la versión anterior (Flask + mutagen), validada pista a pista.
"""

import gzip
import hashlib
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import id3lite

# ---------------------------------------------------------------- configuración

MUSIC_DIR = Path(os.environ.get("MUSIC_DIR", Path.home() / "Música")).expanduser().resolve()
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", 5000))

BASE_DIR = Path(__file__).resolve().parent
CACHE_FILE = BASE_DIR / ".cache" / "library.json"
LYRICS_CACHE_FILE = BASE_DIR / ".cache" / "lyrics.json"
STATIC_DIR = BASE_DIR / "static"

# Extensiones/nombres que delatan una carátula
IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
COVER_NAME_RE = re.compile(r"^(cover|folder|front|album|art)", re.IGNORECASE)

# Letra: LRCLIB (base de datos libre y colaborativa; sin clave de API)
LRCLIB_URL = "https://lrclib.net/api/get"
LRCLIB_UA = "MiMusica/2.0 (personal self-hosted player)"
LRCLIB_MISS_TTL = 30 * 86400      # no re-sondear "sin letra" durante 30 días

# "Sonando ahora" (puente Discord): registro de qué reproduce cada cliente
# (web o Android) vía POST /api/now-playing. El puente lo consulta con GET.
NP_STALE_S = 75.0                 # sin latido este tiempo → se da por detenido
NP_MAX_BODY = 8192                # tope del cuerpo POST en bytes

# ---------------------------------------------------------------- estado global

_lock = threading.Lock()          # protege el estado compartido
_LIB = None                       # {"sig", "tracks", "body", "gz", "etag"}
_META = {}                        # rel -> {"mtime", "size", "meta"} (caché disco)
_META_DIRTY = False
_COVERS = {}                      # clave -> (mtime, size, mime, bytes)  (LRU)
_COVER_BYTES = 0
_COVER_MAX = 64 * 1024 * 1024     # tope de la caché de portadas
_STATIC = {}                      # nombre -> {"body", "gz", "etag", "type"}
_LYRICS = {}                      # rel -> {"mtime", "size", "data"|"miss", "ts"}
_DATE_CACHE = ["", 0.0]           # [texto, monotonic] cabecera Date, refresco 1 s
_NP_LOCK = threading.Lock()       # protege _NP (now playing)
_NP = {}                          # source -> {"data": {...}, "ts": float}


# ---------------------------------------------------------------- caché de metadatos

def _load_meta_cache():
    global _META
    try:
        with open(CACHE_FILE, "rb") as f:
            data = json.load(f)
        _META = data.get("files", {})
    except Exception:
        _META = {}


def _save_meta_cache():
    """Guarda la caché de forma atómica (tmp + rename)."""
    global _META_DIRTY
    if not _META_DIRTY:
        return
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "files": _META}, f, separators=(",", ":"))
        os.replace(tmp, CACHE_FILE)
        _META_DIRTY = False
    except Exception as e:
        print("aviso: no se pudo guardar la caché:", e, file=sys.stderr)


def _load_lyrics_cache():
    global _LYRICS
    try:
        with open(LYRICS_CACHE_FILE, "rb") as f:
            _LYRICS = json.load(f).get("tracks", {})
    except Exception:
        _LYRICS = {}


def _save_lyrics_cache():
    """Guarda la caché de letras de forma atómica (tmp + rename)."""
    try:
        LYRICS_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = LYRICS_CACHE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "tracks": _LYRICS}, f,
                      ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, LYRICS_CACHE_FILE)
    except Exception as e:
        print("aviso: no se pudo guardar la caché de letras:", e, file=sys.stderr)


# ---------------------------------------------------------------- letra (LRCLIB)

def _fetch_lyrics(track: dict):
    """Consulta LRCLIB -> {"synced", "plain", "instrumental"}.

    Lanza HTTPError(404) si no existe letra; URLError/TimeoutError si falla
    la red (en ese caso NO se cachea el resultado).
    """
    params = {
        "track_name": track["title"],
        "artist_name": track["artist"] or "",
        "album_name": track["album"] or "",
    }
    if track.get("duration"):
        params["duration"] = str(track["duration"])
    url = LRCLIB_URL + "?" + urllib.parse.urlencode(
        {k: v for k, v in params.items() if v})
    req = urllib.request.Request(url, headers={"User-Agent": LRCLIB_UA})
    with urllib.request.urlopen(req, timeout=12) as r:
        d = json.load(r)
    return {
        "synced": d.get("syncedLyrics") or None,
        "plain": d.get("plainLyrics") or None,
        "instrumental": bool(d.get("instrumental")),
    }


def find_cover_image(path: Path):
    """Busca una imagen de carátula: carpeta de la pista y carpetas padre
    hasta MUSIC_DIR. Prefiere nombres tipo cover/folder/front/album."""
    for directory in path.parents:
        if not directory.is_relative_to(MUSIC_DIR):
            break
        try:
            entries = [
                e for e in os.scandir(directory)
                if e.is_file() and Path(e.name).suffix.lower() in IMG_EXTS
            ]
        except OSError:
            continue
        if not entries:
            continue
        preferred = [e for e in entries if COVER_NAME_RE.match(e.name)]
        pool = preferred or entries
        pool.sort(key=lambda e: (
            0 if COVER_NAME_RE.match(e.name) else 1,
            len(e.name),
            e.name.lower(),
        ))
        return Path(pool[0].path)
    return None


# ---------------------------------------------------------------- escaneo

def _rel_to_id(path: Path) -> str:
    return path.relative_to(MUSIC_DIR).as_posix()


def _sort_key(t):
    return (
        t["artist"] or "\uffff",
        t["album"] or "\uffff",
        t["disk"] if t["disk"] is not None else 1,
        t["track"] if t["track"] is not None else 10**6,
        t["title"],
    )


def _entry_meta(rel: str, path: Path, size: int, mtime_ns: int) -> dict:
    """Metadatos de un fichero: caché en memoria/disco o parseo con id3lite."""
    global _META_DIRTY
    hit = _META.get(rel)
    if hit and hit.get("mtime") == mtime_ns and hit.get("size") == size:
        return hit["meta"]
    meta, apic = id3lite.read_with_cover(str(path))
    # carátula: URL embebida (mp3) o imagen de disco
    cover = f"/api/cover/{_rel_to_id(path)}" if apic else None
    if not cover:
        img = find_cover_image(path)
        if img is not None:
            cover = f"/api/cover/{_rel_to_id(img)}"
    meta = {
        "title": meta["title"], "artist": meta["artist"], "album": meta["album"],
        "duration": meta["duration"], "track": meta["track"], "disk": meta["disk"],
        "cover": cover,
    }
    _META[rel] = {"mtime": mtime_ns, "size": size, "meta": meta}
    _META_DIRTY = True
    return meta


def scan():
    """Recorre MUSIC_DIR (solo stat) y reconstruye la biblioteca si cambió."""
    global _LIB
    if not MUSIC_DIR.is_dir():
        body = json.dumps({"musicDir": str(MUSIC_DIR), "tracks": []},
                          ensure_ascii=False).encode()
        return {"sig": "empty", "tracks": [], "body": body, "gz": None,
                "etag": '"empty"'}

    entries = []
    root_str = str(MUSIC_DIR)
    plen = len(root_str)
    for root, dirs, files in os.walk(root_str):
        dirs.sort()
        # Ruta relativa con operaciones de string puras: pathlib cuesta ~4× más
        # por fichero y scan() se ejecuta en CADA petición /api/tracks (ruta
        # caliente). La salida (rel, tamaño, mtime) es idéntica a la versión
        # anterior, así que la firma y la detección en caliente no cambian.
        rel_root = root[plen:].lstrip("/") if root.startswith(root_str) else ""
        for name in files:
            if name.lower().endswith(".mp3"):
                try:
                    st = os.stat(os.path.join(root, name))
                except OSError:
                    continue
                entries.append((f"{rel_root}/{name}" if rel_root else name,
                                st.st_size, st.st_mtime_ns))
    entries.sort()

    sig = hashlib.sha1(
        "\n".join(f"{r}|{s}|{m}" for r, s, m in entries).encode()
    ).hexdigest()

    with _lock:
        if _LIB is not None and _LIB["sig"] == sig:
            return _LIB

        tracks = []
        for rel, size, mtime_ns in entries:
            m = _entry_meta(rel, MUSIC_DIR / rel, size, mtime_ns)
            tracks.append({
                "id": rel,
                "url": f"/stream/{rel}",
                "title": m["title"], "artist": m["artist"], "album": m["album"],
                "duration": m["duration"], "track": m["track"], "disk": m["disk"],
                "cover": m["cover"],
            })
        tracks.sort(key=_sort_key)

        body = json.dumps(
            {"musicDir": str(MUSIC_DIR), "tracks": tracks},
            ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
        gz = gzip.compress(body, 6) if len(body) > 512 else None
        _LIB = {
            "sig": sig,
            "tracks": tracks,
            "body": body,
            "gz": gz,
            "etag": '"' + hashlib.sha1(body).hexdigest()[:20] + '"',
        }
    _save_meta_cache()
    return _LIB


# ---------------------------------------------------------------- rutas seguras

def _safe_path(rel: str):
    """Ruta absoluta dentro de MUSIC_DIR o None (anti path-traversal)."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    p = (MUSIC_DIR / rel)
    try:
        p = p.resolve()
        if not p.is_relative_to(MUSIC_DIR):
            return None
    except (OSError, ValueError):
        return None
    return p


# ---------------------------------------------------------------- servidor HTTP

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MiMusica/2.0"
    sys_version = ""
    timeout = 30  # cierra conexiones keep-alive inactivas

    # --- utilidades de respuesta -------------------------------------------

    def _wants_gzip(self):
        return "gzip" in self.headers.get("Accept-Encoding", "")

    def _http_date(self):
        """Cabecera Date cacheada (granularidad 1 s, válida según RFC 9110):
        evita formatear la fecha en cada respuesta."""
        now = time.monotonic()
        if now - _DATE_CACHE[1] >= 1.0:
            _DATE_CACHE[0] = self.date_time_string()
            _DATE_CACHE[1] = now
        return _DATE_CACHE[0]

    def _send(self, status, headers, body: b"", head: bool = False,
              content_length: int = None):
        if isinstance(headers, str):
            headers = {"Content-Type": headers}
        # comprimir solo si no viene ya precomprimido
        if body and content_length is None and "Content-Encoding" not in headers \
                and self._wants_gzip() and len(body) > 512 and \
                headers.get("Content-Type", "").split(";")[0] in (
                    "text/html", "text/css", "application/javascript", "application/json"):
            body = gzip.compress(body, 6)
            headers["Content-Encoding"] = "gzip"
        headers["Content-Length"] = str(
            len(body) if content_length is None else content_length)
        lines = [f"HTTP/1.1 {status}", "Server: MiMusica/2.0",
                 f"Date: {self._http_date()}"]
        for k, v in headers.items():
            lines.append(f"{k}: {v}")
        blob = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        try:
            self.wfile.write(blob)
            if body and not head:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _304(self, etag: str, extra: dict = None):
        h = {"ETag": etag}
        if extra:
            h.update(extra)
        self._send(304, h, b"")

    def _etag_ok(self, etag: str) -> bool:
        inm = self.headers.get("If-None-Match")
        return bool(inm) and (inm.strip() == etag or f'W/{etag}' == inm.strip())

    def _error(self, code: int, text: str, head: bool = False):
        self._send(code, "text/plain; charset=utf-8", text.encode())

    # --- enrutado ------------------------------------------------------------

    def do_GET(self):
        self._route(False)

    def do_HEAD(self):
        self._route(True)

    def do_POST(self):
        path = unquote(self.path.split("?", 1)[0])
        try:
            if path == "/api/now-playing":
                self._now_playing_post()
            else:
                self._error(404, "404 Not Found")
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            import traceback
            traceback.print_exc()
            try:
                self._error(500, "500 Internal Server Error")
            except Exception:
                self.close_connection = True

    def _route(self, head: bool):
        path = unquote(self.path.split("?", 1)[0])
        try:
            if path in ("/", "/index.html"):
                self._static("index.html", head)
            elif path.startswith("/static/"):
                self._static(path[len("/static/"):], head)
            elif path == "/api/tracks":
                self._tracks(head)
            elif path == "/api/now-playing":
                self._now_playing_get(head)
            elif path.startswith("/api/lyrics/"):
                self._lyrics(path[len("/api/lyrics/"):], head)
            elif path.startswith("/api/cover/"):
                self._cover(path[len("/api/cover/"):], head)
            elif path.startswith("/stream/"):
                self._stream(path[len("/stream/"):], head)
            else:
                self._error(404, "404 Not Found", head)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            import traceback
            traceback.print_exc()
            try:
                self._error(500, "500 Internal Server Error", head)
            except Exception:
                self.close_connection = True

    # --- estáticos -------------------------------------------------------------

    def _static(self, name: str, head: bool):
        s = _STATIC.get(name)
        if s is None:
            self._error(404, "404 Not Found", head)
            return
        if self._etag_ok(s["etag"]):
            self._304(s["etag"], {"Cache-Control": "public, max-age=0, must-revalidate"})
            return
        h = {
            "Content-Type": s["type"],
            "ETag": s["etag"],
            "Cache-Control": "public, max-age=0, must-revalidate",
        }
        gz = s.get("gz")
        if gz and self._wants_gzip():
            h["Content-Encoding"] = "gzip"      # ya viene comprimido de arranque
            self._send(200, h, gz, head)
        else:
            self._send(200, h, s["body"], head)

    # --- /api/tracks -----------------------------------------------------------

    def _tracks(self, head: bool):
        lib = scan()
        if self._etag_ok(lib["etag"]):
            self._304(lib["etag"], {"Cache-Control": "no-cache"})
            return
        h = {
            "Content-Type": "application/json; charset=utf-8",
            "ETag": lib["etag"],
            "Cache-Control": "no-cache",
        }
        body = lib["body"]
        if lib["gz"] and self._wants_gzip():
            body = lib["gz"]
            h["Content-Encoding"] = "gzip"
        self._send(200, h, body, head)

    # --- /api/now-playing (puente Discord) ----------------------------------------

    def _now_playing_post(self):
        """Un cliente (web o Android) informa de qué suena.

        Cuerpo JSON: {source, id, title, artist, album, duration, position,
        playing, cover?}. Se guarda en memoria por origen con el timestamp
        del servidor; el puente de Discord lo lee con GET. Sin autenticación
        (misma política que el resto de la API: red local de confianza).
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._send(411, "text/plain; charset=utf-8",
                       b"Content-Length required")
            return
        if length > NP_MAX_BODY:
            self._send(413, "text/plain; charset=utf-8", b"Payload too large")
            return
        try:
            d = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(d, dict):
                raise ValueError("no es un objeto JSON")
        except Exception:
            self._send(400, "application/json", b'{"error": "JSON invalido"}')
            return

        def s(key, maxlen):
            v = d.get(key)
            return v.strip()[:maxlen] if isinstance(v, str) else ""

        def num(key):
            v = d.get(key)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                return 0.0
            return min(float(v), 7 * 86400.0)

        source = s("source", 32).lower() or "other"
        data = {
            "id": s("id", 1024),
            "title": s("title", 300),
            "artist": s("artist", 300),
            "album": s("album", 300),
            "duration": num("duration"),
            "position": num("position"),
            "playing": bool(d.get("playing")),
            "cover": s("cover", 2048) or None,
        }
        with _NP_LOCK:
            _NP[source] = {"data": data, "ts": time.time()}
        self._send(200, {"Content-Type": "application/json"}, b'{"ok":true}')

    def _now_playing_get(self, head: bool):
        """"Sonando ahora" actual para el puente de Discord.

        Gana la fuente más reciente que esté reproduciendo; si ninguna
        reproduce, se devuelve la más reciente con playing=false (para que
        el puente limpie el status). Los reportes sin latido durante
        NP_STALE_S se descartan. La portada se resuelve de la biblioteca
        (caché en memoria, sin re-escaneo) a partir del id de la pista.
        """
        now = time.time()
        with _NP_LOCK:
            fresh = [(e["ts"], src, e["data"]) for src, e in _NP.items()
                     if e["ts"] > now - NP_STALE_S]
        pool = [x for x in fresh if x[2]["playing"]] or fresh
        if not pool:
            out = {"playing": False}
        else:
            ts, src, data = max(pool, key=lambda x: x[0])
            cover = data.get("cover")
            lib = _LIB                        # referencia atómica; sin lock
            if data["id"] and lib is not None:
                for t in lib["tracks"]:
                    if t["id"] == data["id"]:
                        if t.get("cover"):
                            cover = t["cover"]
                        break
            out = {
                "playing": bool(data["playing"]),
                "source": src,
                "id": data["id"],
                "title": data["title"],
                "artist": data["artist"],
                "album": data["album"],
                "duration": data["duration"],
                "position": data["position"],
                "cover": cover,
                "ts": ts,
            }
        body = json.dumps(out, ensure_ascii=False).encode("utf-8")
        self._send(200, {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-cache",
        }, body, head)

    # --- /api/lyrics -------------------------------------------------------------

    def _lyrics(self, rel: str, head: bool):
        """Letra de una pista desde LRCLIB, con caché persistente en disco.

        Cada pista se consulta una sola vez (se valida por mtime+tamaño del
        fichero). Los "sin letra" también se cachean, con caducidad de 30 días.
        """
        lib = scan()
        track = next((t for t in lib["tracks"] if t["id"] == rel), None)
        if track is None:
            self._error(404, "404 Not Found", head)
            return

        mtime = size = 0
        p = _safe_path(rel)
        if p is not None:
            try:
                st = p.stat()
                mtime, size = st.st_mtime_ns, st.st_size
            except OSError:
                pass

        entry = _LYRICS.get(rel)
        if entry and entry.get("mtime") == mtime and entry.get("size") == size:
            if "data" in entry:
                self._send_lyrics(entry["data"], head)
                return
            if entry.get("miss") and time.time() - entry.get("ts", 0) < LRCLIB_MISS_TTL:
                self._send_lyrics({"miss": True}, head)
                return

        try:
            data = _fetch_lyrics(track)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                with _lock:
                    _LYRICS[rel] = {"mtime": mtime, "size": size,
                                    "miss": True, "ts": time.time()}
                _save_lyrics_cache()
                self._send_lyrics({"miss": True}, head)
                return
            self._send_lyrics({"error": f"LRCLIB respondió {e.code}"}, head)
            return
        except Exception:
            self._send_lyrics({"error": "no se pudo conectar con LRCLIB"}, head)
            return

        with _lock:
            _LYRICS[rel] = {"mtime": mtime, "size": size, "data": data,
                            "ts": time.time()}
        _save_lyrics_cache()
        self._send_lyrics(data, head)

    def _send_lyrics(self, obj: dict, head: bool):
        code = 503 if "error" in obj else 200
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-cache",
        }, body, head)

    # --- /api/cover -------------------------------------------------------------

    def _cover(self, rel: str, head: bool):
        p = _safe_path(rel)
        if p is None or not p.is_file():
            self._error(404, "404 Not Found", head)
            return
        try:
            st = p.stat()
        except OSError:
            self._error(404, "404 Not Found", head)
            return

        if p.suffix.lower() == ".mp3":
            key = f"{rel}|{st.st_mtime_ns}|{st.st_size}"
            with _lock:
                hit = _COVERS.get(key)
            if hit is None:
                apic = id3lite.cover(str(p))
                if apic is not None:
                    mime = apic[0] or "image/jpeg"
                    data = apic[1]
                else:
                    img = find_cover_image(p)
                    if img is None:
                        self._error(404, "404 Not Found", head)
                        return
                    try:
                        data = img.read_bytes()
                    except OSError:
                        self._error(404, "404 Not Found", head)
                        return
                    mime = mimetypes.guess_type(str(img))[0] or "image/jpeg"
                    key = f"{_rel_to_id(img)}|{st.st_mtime_ns}|{st.st_size}"
                with _lock:
                    self._cover_put(key, st.st_mtime_ns, st.st_size, mime, data)
            else:
                mime, data = hit[2], hit[3]
            etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        else:
            mime = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
            data = p.read_bytes()
            etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'

        if self._etag_ok(etag):
            self._304(etag, {"Cache-Control": "public, max-age=300"})
            return
        self._send(200, {
            "Content-Type": mime,
            "ETag": etag,
            "Cache-Control": "public, max-age=300",
            "Accept-Ranges": "bytes",
        }, data, head)

    def _cover_put(self, key, mtime, size, mime, data):
        """Guarda en la caché LRU de portadas (tope _COVER_MAX bytes)."""
        global _COVER_BYTES
        old = _COVERS.pop(key, None)
        if old:
            _COVER_BYTES -= len(old[3])
        _COVERS[key] = (mtime, size, mime, data)
        _COVER_BYTES += len(data)
        while _COVER_BYTES > _COVER_MAX and _COVERS:
            _, _, _, d = _COVERS.pop(next(iter(_COVERS)))
            _COVER_BYTES -= len(d)

    # --- /stream ---------------------------------------------------------------

    def _stream(self, rel: str, head: bool):
        p = _safe_path(rel)
        if p is None or not p.is_file():
            self._error(404, "404 Not Found", head)
            return
        try:
            size = p.stat().st_size
        except OSError:
            self._error(404, "404 Not Found", head)
            return

        etag = f'"{p.stat().st_mtime_ns:x}-{size:x}"'
        range_header = self.headers.get("Range")

        if not range_header:
            if self._etag_ok(etag):
                self._304(etag, {"Accept-Ranges": "bytes"})
                return
            self._send(200, {
                "Content-Type": "audio/mpeg",
                "Accept-Ranges": "bytes",
                "ETag": etag,
                "Cache-Control": "public, max-age=0, must-revalidate",
            }, b"", head, content_length=size)
            if not head:
                self._pipe(p, 0, size)
            return

        m = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
        if not m:
            self._send(416, {"Content-Range": f"bytes */{size}"}, b"", head)
            return
        a, b = m.groups()
        if a == "":
            start = max(size - int(b), 0)
            end = size - 1
        else:
            start = int(a)
            end = int(b) if b else size - 1
        if start >= size or start > end:
            self._send(416, {"Content-Range": f"bytes */{size}"}, b"", head)
            return
        end = min(end, size - 1)
        length = end - start + 1
        self._send(206, {
            "Content-Type": "audio/mpeg",
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{size}",
            "ETag": etag,
        }, b"", head, content_length=length)
        if not head:
            self._pipe(p, start, length)

    def _pipe(self, p: Path, start: int, length: int):
        """Volcado del fichero al socket: sendfile() (copia cero) con respaldo.

        sendfile exige socket EN BLOQUEO: Handler.timeout pone la conexión en
        modo no bloqueante (O_NONBLOCK) y, sin esto, sendfile reventaba con
        EAGAIN en cuanto se llenaba el buffer TCP (clientes lentos por
        Wi-Fi/LAN), matando el stream a media canción y obligando al cliente
        a volver a pedirla desde el principio.
        """
        self.wfile.flush()
        sent = 0
        try:
            out_fd = self.connection.fileno()
            self.connection.settimeout(None)              # en bloqueo durante el volcado
            try:
                with open(p, "rb") as f:
                    in_fd = f.fileno()
                    while sent < length:
                        n = os.sendfile(out_fd, in_fd, start + sent, length - sent)
                        if not n:
                            break
                        sent += n
            finally:
                self.connection.settimeout(self.timeout)  # restaurar timeout keep-alive
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
            return
        except OSError:
            # sendfile no disponible o falló: respaldo por bloques desde donde íbamos
            try:
                with open(p, "rb") as f:
                    f.seek(start + sent)
                    remaining = length - sent
                    while remaining > 0:
                        chunk = f.read(min(remaining, 256 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    # --- logging ------------------------------------------------------------------

    def handle_one_request(self):
        """Cierra en silencio si el cliente se va (keep-alive/abort): evita
        escupir tracebacks de ConnectionReset/Timeout por cada reconexión."""
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError,
                BrokenPipeError, TimeoutError):
            self.close_connection = True

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


# ---------------------------------------------------------------- arranque

def _preload_static():
    types = {
        "index.html": "text/html; charset=utf-8",
        "style.css": "text/css; charset=utf-8",
        "app.js": "application/javascript; charset=utf-8",
    }
    for name, ctype in types.items():
        p = STATIC_DIR / name
        try:
            body = p.read_bytes()
        except OSError as e:
            print(f"aviso: no se pudo cargar {name}: {e}", file=sys.stderr)
            continue
        _STATIC[name] = {
            "body": body,
            # gzip precalculado al arrancar (nivel 9, sólo se hace una vez):
            # cero CPU de compresión en cada petición estática.
            "gz": gzip.compress(body, 9) if len(body) > 512 else None,
            "type": ctype,
            "etag": '"' + hashlib.sha1(body).hexdigest()[:20] + '"',
        }


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # rendimiento: aceptcola más grande y sin Nagle
    request_queue_size = 256

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        super().server_bind()


def main():
    if not MUSIC_DIR.is_dir():
        print(f"¡Ojo! La carpeta de música no existe: {MUSIC_DIR}")
    _load_meta_cache()
    _load_lyrics_cache()
    _preload_static()

    # precalentar la biblioteca en segundo plano (el servidor responde ya)
    threading.Thread(target=scan, daemon=True, name="scan-warmup").start()

    srv = Server((HOST, PORT), Handler)
    print(f"♪  Música en: {MUSIC_DIR}", flush=True)
    print(f"♪  Abre en el navegador: http://localhost:{PORT}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _save_meta_cache()
        srv.server_close()
        print("♪  Caché guardada. Hasta pronto.")


if __name__ == "__main__":
    main()
