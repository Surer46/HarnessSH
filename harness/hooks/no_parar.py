"""Hook Stop del orquestador: el ciclo no se queda quieto por accidente.

Bloquea el fin del turno (decision "block") si se cumplen todas:
- no hay ningún ejecutor corriendo (estado/*.vivo.json);
- no hay pausa (estado/PAUSA) y no es horario de cierre (cierre_desde..red_seguridad_hasta),
  salvo que el usuario haya pedido extensión (estado/EXTENSION de menos de 24 h);
- no es ya la segunda vuelta del hook (stop_hook_active), para no entrar en bucle.

El ciclo solo se cierra cuando Zuy lo pide (tablero pausa) o por el horario.
"""
import datetime
import glob
import json
import os
import sys
import time

# Datos del proyecto: FLUJO_DATOS o, en una copia portátil, la carpeta del harness (dos niveles arriba).
_RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DATOS = os.environ.get("FLUJO_DATOS") or _RAIZ
ESTADO = os.path.join(DATOS, "estado")


def _min(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def en_cierre(ahora=None):
    try:
        with open(os.path.join(DATOS, "config.json"), encoding="utf-8") as f:
            h = json.load(f).get("horario") or {}
        ini, fin = _min(h["cierre_desde"]), _min(h["red_seguridad_hasta"])
    except Exception:
        return False
    ahora = ahora or datetime.datetime.now()
    t = ahora.hour * 60 + ahora.minute
    return ini <= t < fin if ini <= fin else (t >= ini or t < fin)


def extension_activa():
    try:
        return time.time() - os.path.getmtime(os.path.join(ESTADO, "EXTENSION")) < 24 * 3600
    except OSError:
        return False


def main() -> int:
    try:
        datos = json.load(sys.stdin)
    except Exception:
        datos = {}
    if datos.get("stop_hook_active"):
        return 0
    if glob.glob(os.path.join(ESTADO, "*.vivo.json")):
        return 0
    if os.path.exists(os.path.join(ESTADO, "PAUSA")):
        return 0
    if en_cierre() and not extension_activa():
        return 0
    print(json.dumps({
        "decision": "block",
        "reason": ("Ningún ejecutor está trabajando y no es horario de cierre ni hay pausa. "
                   "El ciclo no se detiene solo: audita o fusiona lo pendiente y escribe y lanza el siguiente bloque "
                   "(o auditoría AUD-<B>). Si de verdad solo falta una respuesta de Zuy, déjalo dicho y termina."),
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
