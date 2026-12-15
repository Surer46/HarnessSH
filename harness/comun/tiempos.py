"""Los tiempos límite del harness: todos salen de config.json y aquí está la lista completa, con su valor por omisión.

Cada clave es «sección.nombre» de config.json. Un valor que no sirve (texto, negativo) no detiene a nadie: rige el de
por omisión y «flujo.cmd revisar» lo marca. Los cambios rigen sin cerrar nada, también para lo que ya está corriendo.
"""
import json
import math
import os

from harness.comun import ui

# clave: (por omisión, unidad, ¿0 = sin límite?, para qué)
TIEMPOS = {
    "supervisor.max_min_tarea": (60, "min", True, "un intento completo de un ejecutor"),
    "supervisor.espera_cuota_min": (60, "min", False, "ejecutor sin cuota, si la CLI no dijo hasta cuándo"),
    "limites.max_min_comando": (10, "min", True, "un comando de shell del ejecutor, también si la CLI lo pasó a segundo plano"),
    "limites.max_min_respuesta_api": (10, "min", True, "el silencio de una API antes de darla por caída"),
    "mecanico.max_min_paso": (0, "min", True, "un paso del mecánico"),
    "verificacion.max_min_paso": (0, "min", True, "un paso de la verificación (compilar, pruebas, interfaz)"),
    "verificacion.max_min_espera": (30, "min", True, "la espera del turno (candado y «ocupado»)"),
    "verificacion.sin_tocar_s": (210, "s", False, "PC sin uso antes de una prueba que escribe con el teclado"),
    "publicar.max_s_git": (180, "s", False, "una orden de git al publicar"),
    "coordinacion.max_s_git": (120, "s", False, "una orden de git con los satélites"),
    "coordinacion.intervalo_s": (120, "s", False, "cada cuánto se revisa GitHub"),
    # Sin valor propio, el doble de supervisor.max_min_tarea (ver plazo_satelite).
    "coordinacion.max_min_respuesta": (None, "min", True, "la respuesta de un satélite"),
}


def _crudo(cfg, clave):
    seccion, nombre = clave.split(".")
    sec = cfg.get(seccion)
    return sec.get(nombre) if isinstance(sec, dict) else None


def valido(clave, valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        return False
    return valor > 0 or (valor == 0 and TIEMPOS[clave][2])


def tiempo(cfg, clave):
    """El valor que rige, en la unidad de la clave. 0 = sin límite (solo en las que lo admiten)."""
    valor = _crudo(cfg, clave)
    return valor if valido(clave, valor) else TIEMPOS[clave][0]


def vivo(clave, anterior):
    """El valor que dice config.json ahora mismo, para lo que ya está corriendo. Si el archivo no se puede leer (se está
    guardando), sigue el anterior: un guardado a medias no debe cortar nada."""
    try:
        with open(os.path.join(ui.DATOS, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return anterior
    return tiempo(cfg, clave) if isinstance(cfg, dict) else anterior


def plazo_satelite(cfg):
    """Minutos que se espera la respuesta de un satélite; 0 = sin límite."""
    propio = tiempo(cfg, "coordinacion.max_min_respuesta")
    return tiempo(cfg, "supervisor.max_min_tarea") * 2 if propio is None else propio


def malos(cfg):
    """[(clave, valor)] de los que están escritos en config.json y no sirven."""
    return [(k, _crudo(cfg, k)) for k in TIEMPOS if _crudo(cfg, k) is not None and not valido(k, _crudo(cfg, k))]


def lista(cfg):
    """Un renglón por tiempo, con el valor que rige."""
    out = []
    for clave, (_, unidad, _, para) in TIEMPOS.items():
        v = plazo_satelite(cfg) if clave == "coordinacion.max_min_respuesta" else tiempo(cfg, clave)
        out.append(f"{clave} = {f'{v:g} {unidad}' if v else 'sin límite'} · {para}")
    return out
