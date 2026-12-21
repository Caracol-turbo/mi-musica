"""id3lite.py — Lector ID3v2/ID3v1/MP3 ultraleve, sin dependencias.

Solo lee lo que necesita "Mi Música": título, artista, álbum, pista,
disco, duración y carátula embebida (APIC/PIC).

Semántica idéntica a la versión anterior basada en mutagen:
  * texto: primer valor del frame (los multi-valor van separados por NUL)
  * title: recursión al nombre del fichero si la etiqueta está vacía
  * track/disk: entero inicial de etiquetas tipo "3", "3/12"
  * duration: Xing/Info/VBRI si existen; si no, estimación CBR
"""

import os
import re
import zlib

__all__ = ["read", "cover"]

# ------------------------------------------------------------------ utilidades

def _synchsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _unsync(data: bytes) -> bytes:
    """Deshace la sincronización: elimina el 0x00 insertado tras 0xFF."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        c = data[i]
        out.append(c)
        if c == 0xFF and i + 1 < n and data[i + 1] == 0x00:
            i += 1
        i += 1
    return bytes(out)


_CODECS = {0: "iso-8859-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}


def _decode_text(raw: bytes, enc: int) -> str:
    """Decodifica el contenido de un frame de texto (sin su byte de encoding)."""
    codec = _CODECS.get(enc, "iso-8859-1")
    try:
        s = raw.decode(codec, "replace")
    except (UnicodeDecodeError, LookupError):
        s = raw.decode("iso-8859-1", "replace")
    return s.lstrip("\ufeff").split("\x00")[0]


def _num(v):
    """Entero inicial de '3', '3/12'… (igual que la versión anterior)."""
    if not v:
        return None
    m = re.match(r"\s*(\d+)", v)
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ ID3v2

_TEXT_FRAMES = {
    "TIT2": "title", "TT2": "title",
    "TPE1": "artist", "TP1": "artist",
    "TALB": "album", "TAL": "album",
    "TRCK": "track", "TRK": "track",
    "TPOS": "disk",
}


def _parse_apic(body: bytes):
    """APIC (v2.3/v2.4) -> (mime, datos) o None."""
    try:
        if not body:
            return None
        enc = body[0]
        j = body.index(b"\x00", 1)               # MIME terminado en NUL
        mime = body[1:j].decode("iso-8859-1", "replace").strip() or "image/jpeg"
        p = j + 2                                 # NUL + tipo de imagen
        if enc in (1, 2):                         # UTF-16: NUL de 2 bytes
            # La descripción empieza EXACTAMENTE en p (sus unidades de 2 bytes
            # también). El viejo ajuste `p + (p & 1)` desalineaba el barrido
            # cuando p era impar: encontraba el NUL final un carácter antes y
            # devolvía la imagen con un byte \x00 basura delante (JPEG que el
            # navegador se niega a mostrar).
            k = p
            while k + 1 < len(body) and not (body[k] == 0 and body[k + 1] == 0):
                k += 2
            return mime, body[k + 2:]
        k = body.index(b"\x00", p) + 1            # descripción
        return mime, body[k:]
    except Exception:
        return None


def _parse_pic_v22(body: bytes):
    """PIC de ID3v2.2: enc + 'JPG'/'PNG' + tipo + descripción + datos."""
    try:
        enc = body[0]
        fmt = body[1:4].decode("ascii", "replace").lower()
        mime = {"jpg": "image/jpeg", "png": "image/png"}.get(fmt, "image/jpeg")
        p = 5
        if enc in (1, 2):
            k = p + (p & 1)
            while k + 1 < len(body) and not (body[k] == 0 and body[k + 1] == 0):
                k += 2
            return mime, body[k + 2:]
        k = body.index(b"\x00", p) + 1
        return mime, body[k:]
    except Exception:
        return None


def _parse_id3v2(blob: bytes):
    """ blob = cabecera ID3v2 + tag completa -> (campos, apic).

    campos: nombre normalizado -> bytes del frame SIN el byte de encoding.
    """
    version = blob[3]
    flags = blob[5]
    size = _synchsafe(blob[6:10])
    body = blob[10:10 + size]
    global_unsync = bool(flags & 0x80)
    if (flags & 0x10) and version >= 4:           # footer de 10 bytes
        body = body[:-10] if len(body) > size else body

    i, n = 0, len(body)
    fields = {}
    apic = None

    if version == 2:                              # ID3v2.2: 3+3, sin flags
        while i + 6 <= n:
            fid = body[i:i + 3]
            if fid[0] == 0:
                break
            fsz = int.from_bytes(body[i + 3:i + 6], "big")
            data = body[i + 6:i + 6 + fsz]
            i += 6 + fsz
            name = _TEXT_FRAMES.get(fid.decode("ascii", "replace"))
            if name and data:
                fields.setdefault(name, data)
            elif fid == b"PIC" and apic is None:
                apic = _parse_pic_v22(data)
        return fields, apic

    while i + 10 <= n:
        fid = body[i:i + 4]
        if fid[0] == 0:                           # relleno
            break
        if version >= 4:
            fsz = _synchsafe(body[i + 4:i + 8])
        else:
            fsz = int.from_bytes(body[i + 4:i + 8], "big")
        tflags = int.from_bytes(body[i + 8:i + 10], "big")
        data = body[i + 10:i + 10 + fsz]
        i += 10 + fsz
        if len(data) < fsz:
            break                                 # tag truncado

        if version >= 4:
            if tflags & 0x0008:                   # compresión zlib
                try:
                    data = zlib.decompress(data)
                except Exception:
                    continue
            if tflags & 0x0004:                   # cifrado: no soportado
                continue
            if tflags & 0x0001:                   # indicador de longitud
                data = data[4:]
            if (tflags & 0x0002) or global_unsync:
                try:
                    data = _unsync(data)
                except Exception:
                    pass
        elif global_unsync:
            try:
                data = _unsync(data)
            except Exception:
                pass
        elif tflags & 0x0080:                     # compresión (v2.3)
            try:
                data = zlib.decompress(data)
            except Exception:
                continue

        fid_s = fid.decode("ascii", "replace")
        name = _TEXT_FRAMES.get(fid_s)
        if name and data:
            fields.setdefault(name, data)
        elif fid_s == "APIC" and apic is None:
            apic = _parse_apic(data)

    return fields, apic


# ------------------------------------------------------------------ ID3v1

def _parse_id3v1(tag: bytes):
    def txt(b):
        return b.split(b"\x00")[0].decode("iso-8859-1", "replace").strip()
    return {"title": txt(tag[3:33]), "artist": txt(tag[33:63]), "album": txt(tag[63:93])}


# ------------------------------------------------------------------ duración MP3

# (versión, capa) -> tabla de bitrates en kbps (índices 0 y 15 inválidos)
_BITRATES = {
    (3, 1): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448, 0],
    (3, 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 0],
    (3, 3): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0],
    (2, 1): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256, 0],
    (2, 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0],
    (2, 3): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0],
}
_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _lame_delay_padding(win: bytes):
    """(delay, padding) en muestras según la cabecera extendida LAME, o (0, 0).

    `win` empieza donde se lee la cadena de versión ("LAME…"/"L3.99…").
    """
    data = win[:20]
    if not data.startswith((b"LAME", b"L3.99")):
        return 0, 0
    d = data.lstrip(b"EMAL")
    if not d[:1].isdigit():
        return 0, 0
    major = int(d[:1].decode("ascii"))
    rest = d[1:].lstrip(b".")
    minor_s = b""
    for c in rest:
        if 48 <= c <= 57:          # dígito ASCII
            minor_s += bytes([c])
        else:
            break
    if not minor_s:
        return 0, 0
    minor = int(minor_s)
    tail = rest[len(minor_s):]
    if (major, minor) < (3, 90):
        return 0, 0
    if (major, minor) == (3, 90) and tail[-11:-10] == b"(":
        return 0, 0
    if len(tail) < 11:
        return 0, 0
    # la cabecera extendida empieza 11 bytes antes del final de la ventana
    p0 = 9
    payload = win[p0:p0 + 27]
    if len(payload) < 27 or payload[0] >> 4:      # revisión != 0 -> ignorar
        return 0, 0
    delay = ((payload[12] << 4) | (payload[13] >> 4)) & 0xFFF
    padding = (((payload[13] & 0x0F) << 8) | payload[14]) & 0xFFF
    return delay, padding


def _mp3_duration(f, data_start: int, file_size: int, has_id3v1: bool):
    """Duración en segundos, con la misma aritmética que la versión anterior.

    Xing/Info (con corrección LAME de delay/padding), VBRI, o estimación CBR.
    """
    f.seek(data_start)
    buf = f.read(65536)
    i, n = 0, len(buf) - 4
    while i <= n:
        if buf[i] == 0xFF and (buf[i + 1] & 0xE0) == 0xE0:
            b1, b2, b3 = buf[i + 1], buf[i + 2], buf[i + 3]
            ver_id = (b1 >> 3) & 0x03             # 3=MPEG1, 2=MPEG2, 0=MPEG2.5
            layer_bits = (b1 >> 1) & 0x03         # 3=I, 2=II, 1=III
            if ver_id == 1 or layer_bits == 0:
                i += 1
                continue
            br_idx = (b2 >> 4) & 0x0F
            sr_idx = (b2 >> 2) & 0x03
            mode = (b3 >> 6) & 0x03               # 3 = mono
            if br_idx in (0, 15) or sr_idx == 3:
                i += 1
                continue
            layer = {1: 3, 2: 2, 3: 1}[layer_bits]
            version = 1 if ver_id == 3 else (2 if ver_id == 2 else 2.5)
            bitrate = _BITRATES[3 if ver_id == 3 else 2, layer][br_idx] * 1000
            rate = _RATES[ver_id][sr_idx]
            if layer == 1:
                spf = 384
            elif version >= 2 and layer == 3:
                spf = 576
            else:
                spf = 1152

            if layer == 3:
                # --- Xing / Info (offset según versión y modo) ---
                off = (36 if mode != 3 else 21) if version == 1 \
                    else (21 if mode != 3 else 13)
                p = i + off
                if p + 8 <= len(buf) and buf[p:p + 4] in (b"Xing", b"Info"):
                    flags = int.from_bytes(buf[p + 4:p + 8], "big")
                    q = p + 8
                    frames = -1
                    if flags & 0x1:               # deframes
                        if q + 4 <= len(buf):
                            frames = int.from_bytes(buf[q:q + 4], "big")
                        q += 4
                    if flags & 0x2:               # bytes
                        q += 4
                    if flags & 0x4:               # tabla TOC
                        q += 100
                    if flags & 0x8:               # escala VBR
                        q += 4
                    if frames > 0:
                        samples = spf * frames
                        delay, padding = _lame_delay_padding(buf[q:q + 47])
                        samples -= delay + padding
                        if samples < 0:
                            samples = 0
                        return samples / rate
                # --- VBRI (FhG) ---
                p = i + 36
                if p + 20 <= len(buf) and buf[p:p + 4] == b"VBRI":
                    frames = int.from_bytes(buf[p + 16:p + 20], "big")
                    if frames > 0:
                        return spf * frames / rate

            # --- CBR: tamaño de contenido / bitrate (idéntico a mutagen) ---
            audio = file_size - (data_start + i)
            if audio > 0 and bitrate > 0:
                return 8 * audio / bitrate
            return None
        i += 1
    return None


# ------------------------------------------------------------------ API pública

def _parse_file(path):
    """Analiza el fichero una sola vez -> (meta, apic)."""
    file_size = os.path.getsize(path)
    fields: dict = {}
    apic = None
    has_id3v1 = False
    duration = None
    stem = os.path.splitext(os.path.basename(path))[0]

    with open(path, "rb") as f:
        head = f.read(10)
        data_start = 0
        if len(head) >= 10 and head[:3] == b"ID3":
            size = _synchsafe(head[6:10])
            blob = head + f.read(size)
            fields, apic = _parse_id3v2(blob)
            data_start = 10 + size
            if head[5] & 0x10:                    # ID3v2.4 footer
                data_start += 10
        elif file_size >= 128:
            f.seek(file_size - 128)               # ID3v1 como último recurso
            tag = f.read(128)
            if tag[:3] == b"TAG":
                has_id3v1 = True
                for k, v in _parse_id3v1(tag).items():
                    if v:
                        fields[k] = b"\x00" + v.encode("iso-8859-1")  # encoding 0

        duration = _mp3_duration(f, data_start, file_size, has_id3v1)

    def text(name):
        raw = fields.get(name)
        if not raw:
            return None
        return _decode_text(raw[1:], raw[0]) or None

    meta = {
        "title": text("title") or stem,
        "artist": text("artist") or "",
        "album": text("album") or "",
        "track": _num(text("track")),
        "disk": _num(text("disk")),
        "duration": round(duration) if duration else None,
    }
    return meta, apic


def read(path):
    """Metadatos del fichero: title/artist/album/track/disk/duration."""
    meta, _ = _parse_file(path)
    return meta


def cover(path):
    """Carátula embebida -> (mime, bytes) o None."""
    _, apic = _parse_file(path)
    return apic


def read_with_cover(path):
    """Un solo parseo -> (meta, apic)."""
    return _parse_file(path)
