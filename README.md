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

## Rendimiento (medido el 2026-12-20 en esta máquina)

Arch Linux · 8 núcleos · 15 GiB RAM · biblioteca: 89 MP3 / 500 MiB ·
pruebas por **localhost** (loopback: el throughput es el techo posible; en red
real será menor, pero el consumo de CPU/RAM del servidor se mantiene) ·
benchmark con script Python de biblioteca estándar (RSS y CPU leídos de `/proc`).

### Arranque y memoria

| Métrica | Valor |
|---|---|
| Lanzar proceso → puerto TCP escuchando | ≈ 0,3 s |
| 1ª petición `/api/tracks` con caché en disco | 39 ms |
| Escaneo ID3 completo sin caché (89 pistas) | ≈ 0,3 s hasta biblioteca lista |
| RAM en reposo | **27,7 MiB** |
| RAM tras servir la biblioteca entera 3 veces | 29,0 MiB (sendfile no infla la RAM) |
| RAM tras uso prolongado (portadas cacheadas) | ≈ 60 MiB (tope LRU: 64 MiB) |

### API, estáticos y compresión

CPU del servidor por petición (medida vía `/proc`, 300 peticiones):

| Métrica | Valor |
|---|---|
| `GET /api/tracks` 200 (50 peticiones) | mediana **1,2 ms** · p95 1,3 ms · máx 1,7 ms |
| `GET /api/tracks` 304 con ETag (30 peticiones) | mediana **1,2 ms** |
| Estático `app.js` (gzip) | **~1800 req/s** · 0,27 ms CPU/req · lat 0,52 ms |
| Estático `style.css` / `index.html` (gzip) | ~1800–2000 req/s · ~0,23–0,30 ms CPU/req |
| JSON de la API con gzip | 37 KB → 3,5 KB (**10,8×**) |

### Streaming (sendfile, copia cero)

| Escenario | Throughput | CPU del servidor |
|---|---|---|
| Biblioteca completa en secuencial (lectura de disco) | 338 MiB/s | 0,42 s (28 % de 1 núcleo) |
| 16 clientes en paralelo (página cacheada) | 2719 MiB/s | 0,12 s |
| 32 clientes en paralelo (página cacheada) | 3095 MiB/s | 0,10 s |

> El audio necesita ≈ 0,02–0,04 MiB/s por stream (128–320 kbps): con una mil
> parte del throughput anterior habría para decenas de oyentes simultáneos.

- **Cero dependencias**: solo biblioteca estándar de Python 3.9+ (antes: Flask + mutagen).
- **Streaming con `os.sendfile()`** (copia cero): la CPU apenas trabaja al
  reproducir, incluso con muchas pistas en paralelo.
- **Caché persistente de metadatos** (`.cache/library.json`): el arranque no
  re-analiza los MP3; solo se parsean los ficheros nuevos o modificados.
- **Detección en caliente**: los MP3 que añadas o borres aparecen al recargar
  la página, sin reiniciar el servidor.
- **ETag / 304 / gzip** en estáticos, API y portadas.
- **Estáticos precomprimidos**: el gzip (nivel 9) se calcula una sola vez al
  arrancar, así que cada petición estática cuesta ~0,25 ms de CPU en vez de
  recomprimir en vivo (~3,5× menos).
- **Escaneo sin `pathlib`**: el recorrido de la biblioteca usa operaciones de
  string puras; `/api/tracks` baja de ~3,4 ms a ~0,9 ms de CPU por petición
  (misma salida, misma detección en caliente, byte a byte idéntica).
- **Cabecera `Date` cacheada** (refresco de 1 s): menos formateo por respuesta.
- HTTP/1.1 keep-alive con threads daemon y TCP_NODELAY.

## Comparativa con Jellyfin y Navidrome (datos publicados)

> ⚠️ **Metodología honesta**: los datos de Mi Música son **medidos en esta
> máquina** (tablas de arriba). Los de Navidrome y Jellyfin proceden de
> **pruebas públicas de terceros, en otro hardware y con otras bibliotecas**
> (fuentes al final); sirven como orden de magnitud, no como cara a cara.
> Y no son comparables a partes iguales: Jellyfin y Navidrome son **servidores multimedia completos**
> (transcodificación, multiusuario, metadatos por internet, apps oficiales);
> Mi Música es un **streamer MP3 directo y mínimo**.

| Métrica | Mi Música (medido aquí) | Navidrome (publicado) | Jellyfin (publicado) |
|---|---|---|---|
| Runtime | Python 3 stdlib · 1 proceso | Go · 1 binario | .NET · servidor + ffmpeg |
| RAM en reposo | **≈ 28 MiB** | 14–26 MB típica (picos 94–236) | 139–190 MiB (vacío); 200–460 en uso |
| Arranque | **≈ 0,3 s**; escaneo completo 0,3 s (89 pistas) | ≈ 0,8 s; escaneo 18,9 s (1871 archivos/7 GB) | 3–11 s; escaneo 57,7 s (30 GB) |
| Listado de biblioteca | **~1,2 ms** (89 pistas, local) | 30–53 ms (1871 pistas, VPS ARM 2 núcleos) | ≈ 54 req/s con 50 conexiones |
| Streaming | ver tablas de arriba (loopback) | reproducción directa + transcodificación | reproducción directa ≈ 78 MB/s (1 stream) |
| Transcodificación | No (solo MP3 directo) | Sí (ffmpeg) | Sí (ffmpeg + aceleración HW) |
| Huella en disco | **≈ 0,1 MB de código** | imagen 332 MB; 361 MB de datos tras pruebas | imagen 2,4–2,5 GB |
| RAM recomendada | ≈ 50 MiB (cualquier Pi con Python 3) | 128–256 MB (una Pi 5 de 2 GB va sobrada) | 4–8 GB (documentación oficial) |

**En resumen**: para escuchar los MP3 que ya tienes en disco desde el navegador
o el móvil con la huella mínima (ideal para una Raspberry Pi o un NAS viejo),
Mi Música lo cubre sin más. Si necesitas transcodificar formatos que tu
dispositivo no reproduce, varios usuarios, o metadatos/portadas automáticos de
internet, usa Navidrome (enfocado a música) o Jellyfin (audio/video/fotos) —
a cambio de 10–100× más RAM y de una base de datos que mantener.

**Fuentes** (consultadas el 2026-12-20; hardware y bibliotecas ajenas):

- *Navidrome*: [toolchest.crintech.pro/apps/navidrome](https://toolchest.crintech.pro/apps/navidrome/) (RAM típica 14 MB, pico 94 MB) · [chikewa.com](https://chikewa.com/2026/08/23/navidrome-docker-compose-guide/) (~26 MiB reposo, 40–60 con 1 stream FLAC) · [melonslab.com](https://www.melonslab.com/guides/navidrome-podman) (22 MB; transcodificado ≈ 5,6 s CPU por pista) · [vpsfolio.com](https://vpsfolio.com/navidrome-docker-self-hosting/) (26,1 MB) · [discusión #5289 en GitHub](https://github.com/navidrome/navidrome/discussions/5289) (usuario con 68 MB en reposo) · [benchmark Musonic vs Navidrome 0.64.2](https://musonic.doodz.dev/docs/about/benchmark/) (escaneo 18,9 s, listado 52,7 ms, 156 req/s con 64 clientes — *proyecto competidor, tomar con pinzas*)
- *Jellyfin*: [selfhostbench.com](https://selfhostbench.com/jellyfin-docker-compose/) (186 MiB reposo, pico 406 con transcodificado, 11 s arranque, 12.4) · [noderings.com](https://noderings.com/blog/jellyfin-docker-vps) (157 MiB cgroup / 268 MiB PSS; direct-play ≈ 175 MiB) · [privatebyte.com](https://privatebyte.com/blog/what-actually-runs-on-a-2gb-vps) (139 MiB con biblioteca vacía, imagen 2,4 GB) · [dev.to: Rustyfin vs Jellyfin 12.4](https://dev.to/mensonones/i-built-a-lightweight-jellyfin-alternative-in-rust-here-are-the-benchmarks-10mf) (54 req/s API, direct-play 78 MB/s, escaneo 57,7 s/30 GB) · [homelabproof.com](https://homelabproof.com/guides/jellyfin-cpu-transcoding/) (13 transcodificaciones 1080p→720p en 4 vCPU; direct-play < 1 % de 1 vCPU)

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
- **Status de Discord al estilo Spotify**: si suena algo —desde la web o desde la
  app Android— tu Discord muestra *"Escuchando MiMusica"* con el título, el
  artista, el cronómetro en vivo, la portada del álbum y un botón para abrir el
  reproductor. Ver la sección [Discord](#discord-status-al-estilo-spotify).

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

## Discord: status al estilo Spotify

Cuando suena algo —desde la **web** o desde la **app Android**— tu Discord
muestra el status **"Escuchando MiMusica"** con el título, el artista, el
cronómetro en vivo, la portada del álbum y un botón para abrir el reproductor.

Discord solo muestra este status en su **cliente de escritorio**, y ese cliente
solo admite conexiones **locales**; por eso el puente vive en el PC con Discord
y sondea al servidor (que recibe el reporte de cualquier cliente):

```
[PC servidor]                                [PC cliente con Discord]
 app.py                                       discord_bridge.py
  POST /api/now-playing ◄── la web y el Android reportan   ├─ GET /api/now-playing cada 5 s
  GET  /api/now-playing ◄────────────────────────────────  └─ habla con Discord por IPC local
```

El servidor mantiene el registro en memoria: gana quien reproduce más
recientemente; si ningún cliente reporta durante ~75 s, el status se limpia solo
(al cerrar la pestaña o matar la app no queda nada "colgado").

### Cómo funciona la portada

Discord descarga las imágenes del status desde **sus servidores**, no desde tu
PC, así que una URL privada de tu LAN (`http://192.168.x.x:5000/...`) nunca se
vería — lo documenta el propio Discord. La solución (la misma que usa el plugin
oficial de Discord para Navidrome): el puente **publica cada portada en
[catbox.moe](https://catbox.moe)** (gratuito, sin cuenta, permanente) y usa esa
URL pública. Se cachea por álbum (cada portada se sube una sola vez por sesión
de puente); si la subida falla, el status funciona sin imagen. Para desactivar
la publicación, `--no-cover`.

### Preparación en el PC con Discord (Windows o Linux)

1. Instala Python 3.9+ y la única dependencia del puente:

   ```bash
   pip install pypresence          # Linux
   py -m pip install pypresence    # Windows
   ```

2. Ejecútalo apuntando al servidor (la misma IP que usas en el navegador o en la
   app Android; el Application ID de la aplicación "MiMusica" ya viene por
   defecto):

   ```bash
   python discord_bridge.py --server http://IP-DEL-SERVIDOR:5000
   ```

3. Déjalo corriendo (puedes minimizar la terminal). Si cierras Discord, el puente
   reconecta solo cada 30 s.

Opciones útiles: `--dry-run` (vería qué enviaría sin tocar Discord), `--no-cover`
(desactiva la portada: no se publica nada en catbox.moe), `--interval` (segundos
entre sondeos).

**Arranque automático en Linux** (servicio de usuario systemd):

```ini
# ~/.config/systemd/user/mimusica-bridge.service
[Unit]
Description=MiMusica → Discord bridge
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 /RUTA/A/mi-musica/discord_bridge.py --server http://IP:5000
Restart=always

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now mimusica-bridge
```

**En Windows**: crea un acceso directo a
`pythonw discord_bridge.py --server http://IP:5000` (con `pythonw` no sale
consola) y suéltalo en la carpeta de inicio (`Win+R` → `shell:startup`).

### Solución de problemas

¿Algo no funciona? Ejecuta el **diagnóstico automático** en el PC con Discord
(revisa entorno, servidor, socket IPC de Discord y envía un status de prueba
visible 60 s):

```bash
python diag_discord.py --server http://IP-DEL-SERVIDOR:5000
```

| Síntoma | Causa / arreglo |
|---|---|
| `Discord no disponible (DiscordNotFound)` | El cliente de Discord de escritorio no está abierto en ese PC (la versión web de Discord **no** sirve: el Rich Presence requiere el cliente de escritorio) |
| `servidor inalcanzable` | IP mal puesta o servidor apagado; comprueba que abres `http://IP:5000` en el navegador |
| No aparece el status con música sonando | Discord → Ajustes → **Privacidad de la actividad** → activa "Compartir tu actividad detectada" |
| La portada no aparece | Discord no puede leer URLs de tu LAN: el puente la publica en catbox.moe. Mira el log del puente por si hay "aviso: no se pudo publicar la portada" (¿sin internet? ¿catbox caído?). Se puede desactivar con `--no-cover` |
| Suena en web y en Android a la vez | Gana el que haya reportado más recientemente reproduciendo |

## Arquitectura

```
app.py             Servidor HTTP (stdlib): enrutado, rangos, sendfile, cachés,
                   gzip/ETag y registro "sonando ahora" (/api/now-playing)
id3lite.py         Lector ID3v2.2/2.3/2.4 + ID3v1 + duración MP3 (Xing/VBRI/CBR), sin dependencias
discord_bridge.py  Puente → Discord Rich Presence (se ejecuta en el PC con Discord;
                   única pieza con dependencia externa: pypresence)
static/            Interfaz web (HTML/CSS/JS, sin frameworks)
.cache/            Caché persistente de metadatos (se crea solo)
```
