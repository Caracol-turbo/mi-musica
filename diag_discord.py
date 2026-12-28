#!/usr/bin/env python3
"""Diagnóstico completo del status de Discord (MiMusica → Rich Presence).

Ejecútalo EN EL PC DONDE ESTÁ DISCORD (con el cliente de escritorio abierto):

    python diag_discord.py

Opcionalmente: --server http://IP:5000  (por defecto http://192.168.1.101:5000)

Comprueba, paso a paso: entorno, servidor, socket IPC de Discord (con el
propio detector de pypresence), conexión y envío real de una actividad de
prueba, que se deja visible 60 segundos para que la mires en tu perfil de
Discord de escritorio. Al terminar la limpia.
"""

import argparse
import json
import os
import sys
import time
import traceback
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
    r"""Busca el pipe/socket IPC de Discord con el detector propio de pypresence.

    En Windows usa open() sobre \\?\pipe\discord-ipc-N (sin socket.AF_PIPE,
    que no existe en todos los builds). Devuelve (ruta, error).
    """
    try:
        from pypresence.utils import get_ipc_path
        return get_ipc_path(), None
    except Exception as e:
        return None, f"{e.__class__.__name__}: {e}"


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
    pyver = ".".join(map(str, sys.version_info[:3]))
    print(f"  Python {pyver} sobre {sys.platform}")
    if sys.version_info >= (3, 14):
        print(f"  ⚠ pypresence declara soporte para Python 3.9–3.13; el 3.{sys.version_info[1]}")
        print("    es más nuevo que sus pruebas. Si algo falla más abajo, la")
        print("    solución probable es instalar Python 3.12/3.13 y usarlo con:")
        print("      py -3.12 discord_bridge.py --server ...")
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
    ipc, ipc_err = find_ipc()
    if ipc:
        ok(f"pipe IPC encontrado: {ipc}")
    elif ipc_err:
        bad(f"el detector IPC falló: {ipc_err}")
    else:
        bad("NO hay ningún Discord de escritorio corriendo en este PC")
        print("  → Abre la APLICACIÓN Discord instalada (no discord.com en el navegador)")
        print("    e inicia sesión en la cuenta donde quieres ver el status.")
        print("  → Si Discord está abierto como administrador y esta ventana no,")
        print("    ciérralo y reábrelo sin admin (los pipes no cruzan privilegios).")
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
        traceback.print_exc()
        print("\n  → Si el rastro menciona asyncio/socket, prueba con Python 3.12/3.13:")
        print("      winget install Python.Python.3.13")
        print("      py -3.13 -m pip install pypresence")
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
        traceback.print_exc()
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