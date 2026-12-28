#!/usr/bin/env python3
"""Diagnóstico completo del status de Discord (MiMusica → Rich Presence).

Ejecútalo EN EL PC DONDE ESTÁ DISCORD (con el cliente de escritorio abierto):

    python diag_discord.py

Opcionalmente: --server http://IP:5000  (por defecto http://192.168.1.101:5000)

Comprueba, paso a paso: entorno, servidor, socket IPC de Discord, conexión y
envío real de una actividad de prueba, que se deja visible 60 segundos para
que la mires en tu perfil de Discord de escritorio. Al terminar la limpia.
"""

import argparse
import glob
import json
import os
import socket
import sys
import time
import urllib.request

try:  # consolas de Windows: salida UTF-8 sin caracteres rotos
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DEFAULT_CLIENT_ID = "1586900904974754036"   # aplicación "MiMusica"
DEFAULT_SERVER = "http://192.168.1.101:5000"


def step(n, total, text):
    print(f"\n[{n}/{total}] {text}", flush=True)


def ok(text):
    print(f"  ✓ {text}", flush=True)


def bad(text):
    print(f"  ✗ {text}", flush=True)


def find_ipc():
    """Busca el socket IPC del cliente de Discord (pipe en Windows, unix en Linux/mac)."""
    candidates = []
    if os.name == "nt":
        for i in range(10):
            candidates.append(("pipe", rf"\\.\pipe\discord-ipc-{i}"))
    else:
        dirs = [
            f"/run/user/{os.geteuid()}",
            os.environ.get("XDG_RUNTIME_DIR", ""),
            "/tmp",
            os.environ.get("TMPDIR", ""),
        ]
        for d in dirs:
            if d:
                candidates += [("file", p) for p in glob.glob(os.path.join(d, "discord-ipc-*"))]
    for kind, path in candidates:
        try:
            s = socket.socket(socket.AF_PIPE if kind == "pipe" else socket.AF_UNIX)
            s.settimeout(2)
            s.connect(path)
            s.close()
            return path
        except (OSError, ValueError):
            continue
    return None


def main():
    ap = argparse.ArgumentParser(description="Diagnóstico MiMusica → Discord")
    ap.add_argument("--server", default=DEFAULT_SERVER)
    ap.add_argument("--client-id", default=DEFAULT_CLIENT_ID)
    args = ap.parse_args()
    args.server = args.server.rstrip("/")

    print("=" * 64)
    print("  DIAGNÓSTICO  MiMusica → Discord Rich Presence")
    print("=" * 64)

    # ---- 1) entorno --------------------------------------------------------
    step(1, 5, "Entorno (Python + pypresence)")
    print(f"  Python {sys.version.split()[0]} sobre {sys.platform}")
    try:
        from pypresence import ActivityType, Presence
        ok("pypresence está instalado")
    except ImportError:
        bad("falta 'pypresence'. Instálalo con:  pip install pypresence")
        return 1

    # ---- 2) servidor -------------------------------------------------------
    step(2, 5, f"Servidor MiMusica ({args.server})")
    st = None
    try:
        with urllib.request.urlopen(args.server + "/api/now-playing", timeout=5) as r:
            st = json.load(r)
        ok("responde: " + json.dumps(st, ensure_ascii=False)[:140])
        if st.get("playing"):
            ok(f"además hay algo sonando: {st.get('title')} — {st.get('artist')}")
    except Exception as e:
        bad(f"no responde: {e}")
        print("  → ¿está el servidor encendido? ¿esa IP es la correcta?")

    # ---- 3) Discord de escritorio ------------------------------------------
    step(3, 5, "Cliente de Discord de escritorio")
    ipc = find_ipc()
    if ipc:
        ok(f"socket IPC encontrado: {ipc}")
    else:
        bad("NO hay ningún Discord de escritorio corriendo en este PC")
        print("  → Abre la APLICACIÓN Discord instalada (no discord.com en el navegador)")
        print("    e inicia sesión en la cuenta donde quieres ver el status.")
        print("  → Vuelve a ejecutar este diagnóstico después.")
        return 1

    # ---- 4) conexión + actividad de prueba ----------------------------------
    step(4, 5, "Conexión a Discord y envío de una actividad de prueba")
    rpc = Presence(client_id=args.client_id)
    try:
        rpc.connect()
        ok("conectado al cliente de Discord")
    except Exception as e:
        bad(f"no conecta: {e.__class__.__name__}: {e}")
        return 1
    try:
        rpc.update(
            activity_type=ActivityType.LISTENING,
            details="Prueba de diagnóstico",
            state="Si ves esto, el Rich Presence funciona",
            start=int(time.time()),
        )
        ok("status de prueba ENVIADO a Discord")
    except Exception as e:
        bad(f"no se pudo enviar el status: {e.__class__.__name__}: {e}")
        try:
            rpc.close()
        except Exception:
            pass
        return 1

    # ---- 5) mirar el perfil --------------------------------------------------
    step(5, 5, "MÍRALO AHORA — tienes 60 segundos")
    print("  → En Discord de escritorio haz clic en TU AVATAR (abajo a la izquierda).")
    print("  → En tu perfil debe aparecer:  'Escuchando MiMusica'")
    print("                                  'Prueba de diagnóstico'")
    print("  → Si NO aparece: Ajustes → Privacidad de la actividad → activa")
    print("     'Compartir tu actividad detectada con los demás'.")
    print("     (En la app móvil de Discord NO se muestra: mira en el escritorio.)")
    print("  ...", flush=True)
    t0 = time.time()
    try:
        while time.time() - t0 < 60:
            time.sleep(2)
            print(f"  ({int(time.time() - t0)}s)", end="\r", flush=True)
    except KeyboardInterrupt:
        pass
    print(" " * 40, end="\r")
    try:
        rpc.clear()
        rpc.close()
        ok("status de prueba limpiado — diagnóstico terminado")
    except Exception:
        bad("no se pudo limpiar el status de prueba (cierra y vuelve a abrir Discord)")
    print("\nVEREDICTO: si viste 'Prueba de diagnóstico' en tu perfil, todo funciona;")
    print("el puente debería mostrarte lo que suene en la web. Si NO lo viste,")
    print("el problema son los ajustes de privacidad o mirar en el sitio equivocado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())