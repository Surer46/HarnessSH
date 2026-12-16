"""Cómo se fue el consumo de un turno por API, leído de su registro: peticiones, contexto y fallos de caché."""
import json


def medir(log):
    """{"peticiones", "contexto", "fallos", "reenviado"} o None si el registro no trae consumo por petición. Un fallo de
    caché es una petición que volvió a pagar entera una conversación que ya se había mandado."""
    r, antes, hubo = {"peticiones": 0, "contexto": 0, "fallos": 0, "reenviado": 0}, 0, False
    candidatos = []
    try:
        with open(log, encoding="utf-8") as f:
            for linea in f:
                if '"uso"' not in linea:
                    continue
                d = json.loads(linea)
                if d.get("tipo") != "uso":
                    continue
                u = d["uso"]
                leido, nuevo = (u.get("cache") or {}).get("read") or 0, u.get("input") or 0
                hubo = hubo or leido > 0
                if antes > 8000 and leido < antes / 2:
                    candidatos.append(nuevo)
                antes = leido + nuevo
                r["peticiones"] += 1
                r["contexto"] = max(r["contexto"], antes)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if hubo:  # sin ninguna lectura de caché, el proveedor no la tiene o no la informa: no son fallos
        r["fallos"], r["reenviado"] = len(candidatos), sum(candidatos)
    return r if r["peticiones"] else None
