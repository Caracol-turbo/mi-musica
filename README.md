# 🎵 Mi Música — servicio web para escuchar MP3 del disco

Servicio web ultraleve que escanea una carpeta de tu disco y te permite
escuchar los MP3 desde el navegador con una interfaz completa.

**Cero dependencias**: solo la biblioteca estándar de Python 3.9+.

## Instalación y ejecución

```bash
cd /home/caracol/prueba/mi-musica
python3 app.py
```

Abre en el navegador: **http://localhost:5000**

## Encender y apagar el servicio

`mimusica.sh` es el interruptor del servicio:

```bash
./mimusica.sh            # enciende si está apagado; apaga si está encendido
./mimusica.sh start      # forzar encendido
./mimusica.sh stop       # apagar
./mimusica.sh restart    # reiniciar
./mimusica.sh status     # ¿está corriendo?
```

Detecta el servicio aunque se haya arrancado a mano (localiza el proceso
por el puerto), guarda el PID y el log en `.cache/`, y nunca mata un
proceso que no sea el servicio. Respeta `PORT`, `HOST` y `MUSIC_DIR`.

Truco: añade un alias a tu shell para encenderlo/apagarlo desde cualquier
carpeta: `alias musica='~/prueba/mi-musica/mimusica.sh'`

## Configuración

| Variable    | Por defecto        | Descripción                          |
|-------------|--------------------|--------------------------------------|
| `MUSIC_DIR` | `~/Música`         | Carpeta con los MP3 (se escanea en recursivo) |
| `PORT`      | `5000`             | Puerto del servidor                  |
| `HOST`      | `0.0.0.0`          | Interfaz de escucha                  |

Ejemplo con otra carpeta:

```bash
MUSIC_DIR=~/OtraCarpeta PORT=8080 python3 app.py
```

## Rendimiento (medido en esta máquina, 92 pistas / 500 MB)

| Métrica                    | Valor                |
|----------------------------|----------------------|
| RAM en reposo              | ~27 MB               |
| RAM tras 40 MB de streaming| +0 MB (sendfile)     |
| CPU sirviendo 40 MB        | ~10 ms               |
| Latencia API               | ~4 ms (304: ~4 ms, 0 bytes) |
| API con gzip               | 38 KB → 3,6 KB       |
| Dependencias               | 0 (antes: Flask+mutagen) |

- **Streaming con `os.sendfile()`** (copia cero): la CPU apenas trabaja al
  reproducir, incluso con muchas pistas en paralelo.
- **Caché persistente de metadatos** (`.cache/library.json`): el arranque no
  re-analiza los MP3; solo se parsean los ficheros nuevos o modificados.
- **Detección en caliente**: los MP3 que añadas o borres aparecen al recargar
  la página, sin reiniciar el servidor.
- **ETag / 304 / gzip** en estáticos, API y portadas.
- HTTP/1.1 keep-alive con threads daemon y TCP_NODELAY.

## Funcionalidades

- Escaneo recursivo de MP3 con metadatos ID3 (título, artista, álbum, pista,
  disco, duración) mediante `id3lite.py`, un lector ID3v2/ID3v1/MP3 propio
  validado pista a pista contra mutagen (92/92 idénticos).
- Carátulas: embebidas en el ID3 o ficheros tipo `cover*.jpg`, `folder*.jpg`,
  `front*.jpg`, `album*.jpg`, etc. en la carpeta del álbum o las superiores.
- **Tres vistas**: Canciones (agrupadas por artista con filtros desplegables),
  Álbumes (rejilla con portadas) y Artistas (avatars con sus portadas).
- **Vista de detalle** de álbum y de artista con portada grande, duración total,
  botones *Reproducir* y *Aleatorio*.
- Filtrado automático por artista y por álbum según los metadatos.
- Streaming con soporte de rangos HTTP (avanzar/retroceder sin recargar).
- Reproductor fijo: la música sigue sonando al buscar o navegar.
- Búsqueda instantánea, aleatorio, repetir (lista/pista), volumen persistente, atajos de teclado.
- Controles multimedia del sistema (MediaSession API).
- **Letra de las canciones estilo Spotify**: letras *sincronizadas* (LRC) desde
  [LRCLIB](https://lrclib.net), la base de datos libre y colaborativa (sin clave
  de API). La línea actual se resalta y sigue la reproducción, con auto-scroll y
  fondo difuminado de la portada; tocar una línea salta a ese punto. Si solo hay
  letra sin sincronizar se muestra tal cual; si no existe, se avisa. Cada pista se
  consulta **una sola vez** (caché persistente en `.cache/lyrics.json`, las
  ausencias se re-sondean a los 30 días). Requiere internet.

### Atajos de teclado

| Tecla            | Acción                     |
|------------------|----------------------------|
| `Espacio`        | Play / pausa               |
| `←` / `→`        | Retroceder / avanzar 10 s  |
| `Shift+←` / `→`  | Pista anterior / siguiente |
| `↑` / `↓`        | Volumen                    |
| `N` / `P`        | Siguiente / anterior       |
| `S` / `R`        | Aleatorio / repetir        |
| `M`              | Silencio                   |
| `L`              | Mostrar/ocultar la letra   |
| `/`              | Enfocar la búsqueda        |
| `Esc`            | Volver de una vista detalle|

## Arquitectura

```
app.py        Servidor HTTP (stdlib): enrutado, rangos, sendfile, cachés, gzip/ETag
id3lite.py    Lector ID3v2.2/2.3/2.4 + ID3v1 + duración MP3 (Xing/VBRI/CBR), sin dependencias
static/       Interfaz web (HTML/CSS/JS, sin frameworks)
.cache/       Caché persistente de metadatos (se crea solo)
```
