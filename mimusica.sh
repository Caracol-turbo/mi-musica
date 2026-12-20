#!/usr/bin/env bash
# ============================================================
#  Mi Música — interruptor del servicio
#
#  Uso:
#    ./mimusica.sh            → enciende si está apagado,
#                               apaga si está encendido
#    ./mimusica.sh start      → enciende
#    ./mimusica.sh stop       → apaga
#    ./mimusica.sh restart    → reinicia
#    ./mimusica.sh status     → dice si está corriendo
#
#  Variables opcionales (las mismas del servicio):
#    PORT (5000), HOST (0.0.0.0), MUSIC_DIR (~/Música)
#
#  El PID y el log se guardan en .cache/. Detecta el servicio
#  aunque se haya arrancado a mano (busca el proceso por el
#  puerto) y nunca mata un proceso que no sea el servicio.
# ============================================================
set -u

DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
PORT="${PORT:-5000}"
PIDFILE="$DIR/.cache/mimusica.pid"
LOG="$DIR/.cache/mimusica.log"
APP="$DIR/app.py"

mkdir -p "$DIR/.cache"

# Imprime el PID del servicio si está corriendo; 1 si no.
service_pid() {
    local pid cmd
    # 1) fichero de PID (si existe y el proceso vive y es el nuestro)
    if [ -f "$PIDFILE" ]; then
        pid="$(cat "$PIDFILE" 2>/dev/null || true)"
        case "$pid" in ''|*[!0-9]*) pid="" ;; esac
        if [ -n "$pid" ] && [ -d "/proc/$pid" ]; then
            cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
            case "$cmd" in *app.py*) echo "$pid"; return 0 ;; esac
        fi
    fi
    # 2) adoptar: ¿hay algo escuchando en el puerto? (arrancado a mano)
    pid="$(ss -tlnp 2>/dev/null | grep -m1 ":$PORT " | grep -oP 'pid=\K[0-9]+' || true)"
    if [ -n "$pid" ]; then
        cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
        case "$cmd" in *app.py*) echo "$pid"; return 0 ;; esac
    fi
    return 1
}

running() { service_pid >/dev/null; }

start() {
    local pid
    if pid="$(service_pid)"; then
        echo "♪ El servicio ya está encendido (PID $pid) — http://localhost:$PORT"
        return 0
    fi
    if [ ! -f "$APP" ]; then
        echo "Error: no encuentro $APP" >&2
        return 1
    fi
    cd "$DIR" || return 1
    PORT="$PORT" HOST="${HOST:-0.0.0.0}" MUSIC_DIR="${MUSIC_DIR:-$HOME/Música}" \
        nohup python3 app.py >> "$LOG" 2>&1 &
    local newpid=$!
    echo "$newpid" > "$PIDFILE"

    # esperar a que escuche el puerto (hasta ~10 s); si el proceso muere, salir
    local i
    for i in $(seq 1 40); do
        if ! kill -0 "$newpid" 2>/dev/null; then
            echo "El servicio no pudo arrancar (¿puerto $PORT ocupado?). Últimas líneas del log:" >&2
            tail -3 "$LOG" >&2
            rm -f "$PIDFILE"
            return 1
        fi
        if ss -tln 2>/dev/null | grep -q ":$PORT "; then
            echo "♪ Servicio encendido (PID $newpid)"
            echo "♪ Abre en el navegador: http://localhost:$PORT"
            return 0
        fi
        sleep 0.25
    done
    echo "Aviso: el servicio sigue arrancando; mira el log: $LOG" >&2
    return 1
}

stop() {
    local pid
    if ! pid="$(service_pid)"; then
        rm -f "$PIDFILE"
        echo "El servicio ya está apagado."
        return 0
    fi
    kill "$pid" 2>/dev/null || true
    local i
    for i in $(seq 1 20); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.25
    done
    if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null || true
        sleep 0.3
    fi
    rm -f "$PIDFILE"
    echo "♪ Servicio apagado."
}

status() {
    local pid
    if pid="$(service_pid)"; then
        echo "♪ Encendido (PID $pid) — http://localhost:$PORT"
    else
        echo "Apagado."
    fi
}

case "${1:-toggle}" in
    toggle)
        if running; then stop; else start; fi
        ;;
    start)   start ;;
    stop)    stop ;;
    restart) stop; start ;;
    status)  status ;;
    -h|--help|help)
        sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
        ;;
    *)
        echo "Uso: $0 [start|stop|restart|status]" >&2
        exit 2
        ;;
esac