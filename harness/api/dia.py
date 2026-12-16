"""El día de cada proveedor y cuántas peticiones lleva un ejecutor en él.

Un límite diario no vuelve «en unos minutos»: vuelve cuando el proveedor empieza su día. Gemini lo hace a la medianoche del
Pacífico; de los demás, si no lo dicen en la respuesta, se toma la medianoche UTC. Un servidor local usa la hora de la PC.
"""
import calendar
import json
import os
import re
import time

from harness.comun import configuracion, ui

RE_POR_DIA = re.compile(r"per[ _-]?day|daily|por d[ií]a|diari[oa]", re.I)


def _desfase_pacifico(ahora):
    """Segundos respecto de UTC. Horario de verano: del segundo domingo de marzo al primero de noviembre, a las 2:00."""
    a = time.gmtime(ahora - 8 * 3600).tm_year

    def domingo(mes, n):
        primero = calendar.weekday(a, mes, 1)  # lunes = 0
        return 1 + (6 - primero) % 7 + 7 * (n - 1)
    ini = calendar.timegm((a, 3, domingo(3, 2), 10, 0, 0))  # 2:00 a UTC-8
    fin = calendar.timegm((a, 11, domingo(11, 1), 9, 0, 0))  # 2:00 a UTC-7
    return -7 * 3600 if ini <= ahora < fin else -8 * 3600


def _desfase(proveedor, ahora):
    if proveedor == "gemini":
        return _desfase_pacifico(ahora)
    if proveedor in ("lmstudio", "ollama"):
        return time.localtime(ahora).tm_gmtoff or 0
    return 0


def hoy(proveedor, ahora=None):
    """(«2026-12-16», cuándo empieza el próximo día), según ese proveedor."""
    ahora = ahora or time.time()
    d = _desfase(proveedor, ahora)
    medianoche = (int(ahora + d) // 86400 + 1) * 86400
    reinicio = medianoche - _desfase(proveedor, medianoche - d)  # el cambio de hora puede caer en medio
    return time.strftime("%Y-%m-%d", time.gmtime(ahora + d)), reinicio


def segundos_hasta_reinicio(proveedor, ahora=None):
    ahora = ahora or time.time()
    return int(hoy(proveedor, ahora)[1] - ahora) + 60


# ----------------------------------------------------------------------------------------------- la cuenta
def _ruta(datos, ejecutor):
    return os.path.join(datos, "estado", f"peticiones-{configuracion.slug(ejecutor or 'api')}.json")


def peticiones(datos, ejecutor, proveedor):
    """Cuántas hizo hoy ese ejecutor (el día del proveedor)."""
    try:
        with open(_ruta(datos, ejecutor), encoding="utf-8") as f:
            d = json.load(f)
        return int(d["n"]) if d["dia"] == hoy(proveedor)[0] else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def sumar(datos, ejecutor, proveedor):
    n, ruta = peticiones(datos, ejecutor, proveedor) + 1, _ruta(datos, ejecutor)
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"dia": hoy(proveedor)[0], "n": n}, f)
    ui.reemplazar(ruta + ".tmp", ruta, obligatorio=False)
    return n


def tope(conf):
    """«max_peticiones_dia» de ese ejecutor; 0 = sin tope."""
    v = conf.get("max_peticiones_dia")
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
