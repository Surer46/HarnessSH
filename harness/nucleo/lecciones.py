"""Lecciones propuestas por los ejecutores (<datos>/LECCIONES.md): anotarlas, que el orquestador recomiende y que el
usuario las decida, en la interfaz (tecla l) o con «flujo.cmd».

LECCIONES.md es el único registro: guarda la propuesta, la recomendación y la decisión, y de ahí salen las aprobadas que
van en cada prompt. Es del proyecto: actualizar el harness no lo toca. (Hasta la 3.5.0 las aprobadas se copiaban a
config/instrucciones/base.md, que viene en el ZIP: al actualizar se perdían.)
"""
import datetime
import os
import re
import threading

from harness.comun import ui

CABECERA_LECCIONES = ("# Lecciones propuestas por los ejecutores\n\n"
                      "Las anota el harness desde la línea LECCIÓN de cada entrega. Tú decides, con la tecla «l» de la "
                      "interfaz o con «flujo.cmd leccion-aprobar <n>» y «flujo.cmd leccion-descartar <n>». Las marcadas "
                      "con [x] van en las instrucciones de cada tarea.\n\n")

RE_LECCION = re.compile(r"^- \[( |x|-)\] (\S+) · (\S+) · ([^:]+): (.+)$")
RECOMENDACION, REDACCION, DECISION = "Recomendación del orquestador", "Redacción aprobada", "Decisión"
RE_DETALLE = re.compile(rf"^  - ({RECOMENDACION}|{REDACCION}|{DECISION})(?: \(([^)]*)\))?: (.+)$")
OPCIONES = {"aprobar": "x", "descartar": "-"}
_candado = threading.RLock()  # el supervisor anota y la interfaz decide en el mismo proceso


def _una_linea(texto):
    return " ".join((texto or "").split())


def _lineas(datos):
    path = os.path.join(datos, "LECCIONES.md")
    try:
        with open(path, encoding="utf-8") as f:
            return path, f.read().splitlines()
    except OSError:
        return path, []


def _guardar(path, lineas):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    ui.reemplazar(path + ".tmp", path)


def leer(datos):
    """Todas, en orden: dicts con n (su número, no cambia), estado (« », «x», «-»), fecha, tarea, ejecutor, texto y, si
    están, recomienda («aprobar» o «descartar»), porque (su motivo), redaccion y decision."""
    out = []
    for i, linea in enumerate(_lineas(datos)[1]):
        m = RE_LECCION.match(linea)
        if m:
            out.append(dict(zip(("estado", "fecha", "tarea", "ejecutor", "texto"), m.groups()), n=len(out) + 1,
                            renglon=i, recomienda="", porque="", redaccion="", decision=""))
            continue
        d = RE_DETALLE.match(linea)
        if d and out:
            clave, _, valor = d.groups()
            if clave == RECOMENDACION:
                out[-1]["recomienda"], _, out[-1]["porque"] = valor.partition(" — ")
            else:
                out[-1]["redaccion" if clave == REDACCION else "decision"] = valor
    return out


def listar_lecciones(datos):
    """Las que esperan la decisión del usuario."""
    return [x for x in leer(datos) if x["estado"] == " "]


def aprobadas(datos, ya=""):
    """Los renglones de las aprobadas, para el prompt. Se omiten las que ya están en `ya` (una base anterior a la
    3.6.0 las traía copiadas)."""
    return [f"- {x['redaccion'] or x['texto']} _(de {x['tarea']}, {x['fecha']})_" for x in leer(datos)
            if x["estado"] == "x" and (x["redaccion"] or x["texto"]) not in ya]


def anotar_leccion(datos, texto, tarea, ejecutor):
    texto = _una_linea(texto)
    with _candado:
        path, lineas = _lineas(datos)
        if any(texto in x for x in lineas):
            return  # ya está (otro intento la repitió)
        with open(path, "a", encoding="utf-8") as f:
            if not lineas:
                f.write(CABECERA_LECCIONES)
            f.write(f"- [ ] {datetime.date.today().isoformat()} · {tarea} · {ejecutor}: {texto}\n")


def _buscar(datos, n, estados):
    x = next((x for x in leer(datos) if x["n"] == n), None)
    if not x or x["estado"] not in estados:
        raise ValueError(f"no hay una lección pendiente con el número {n} (mira «flujo.cmd lecciones»)")
    return x


def _detallar(lineas, renglon, clave, valor, cuando=""):
    """Pone (o reemplaza) un detalle debajo de su lección."""
    fin = renglon + 1
    while fin < len(lineas) and RE_DETALLE.match(lineas[fin]):
        fin += 1
    propios = [x for x in lineas[renglon + 1:fin] if RE_DETALLE.match(x).group(1) != clave]
    lineas[renglon + 1:fin] = propios + [f"  - {clave}" + (f" ({cuando})" if cuando else "") + f": {valor}"]


def recomendar_leccion(datos, n, opcion, motivo):
    """Lo que opina el orquestador. No decide: el usuario lo ve como la opción recomendada."""
    if opcion not in OPCIONES:
        raise ValueError("la recomendación es «aprobar» o «descartar»")
    if not _una_linea(motivo):
        raise ValueError("la recomendación necesita su motivo: es lo que lee el usuario para decidir")
    with _candado:
        x = _buscar(datos, n, " ")
        path, lineas = _lineas(datos)
        _detallar(lineas, x["renglon"], RECOMENDACION, f"{opcion} — {_una_linea(motivo)}")
        _guardar(path, lineas)
    return f"Lección {n}: recomendación guardada ({opcion}); la decide el usuario"


def decidir_leccion(datos, n, aprobar, redaccion="", por="usuario"):
    """La decisión del usuario, con su fecha. `redaccion` es el texto propio con el que la aprueba. Una aprobada se puede
    descartar después: deja de ir en los prompts."""
    redaccion = _una_linea(redaccion)
    with _candado:
        x = _buscar(datos, n, " " if aprobar else " x")
        path, lineas = _lineas(datos)
        i = x["renglon"]
        lineas[i] = re.sub(r"^- \[.\]", "- [x]" if aprobar else "- [-]", lineas[i])
        if aprobar and redaccion and redaccion != x["texto"]:
            _detallar(lineas, i, REDACCION, redaccion)
        _detallar(lineas, i, DECISION, "aprobada" if aprobar else "descartada",
                  f"{por}, {datetime.datetime.now():%Y-%m-%d %H:%M}")
        _guardar(path, lineas)
    return (f"Lección {n} aprobada: va en las instrucciones desde la próxima tarea" if aprobar
            else f"Lección {n} descartada")


def describir(datos):
    """Lo que muestra «flujo.cmd lecciones»."""
    out = []
    for x in listar_lecciones(datos):
        out.append(f"{x['n']}. [{x['tarea']} · {x['ejecutor']}] {x['texto']}")
        out.append(f"   Recomendación del orquestador: {x['recomienda']} — {x['porque']}" if x["recomienda"]
                   else "   Sin recomendación del orquestador")
    return "\n".join(out) if out else "No hay lecciones pendientes."
