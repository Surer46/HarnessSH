"""Lecciones propuestas por los ejecutores (LECCIONES.md): anotarlas, listarlas y que el usuario las decida.

Una lección aprobada pasa a las instrucciones base; las decide siempre el usuario (flujo.cmd lecciones).
"""
import datetime
import os
import re

from harness.comun import rutas


# ----------------------------------------------------------------------------------------------- lecciones
CABECERA_LECCIONES = ("# Lecciones propuestas por los ejecutores\n\n"
                      "Las anota el harness desde la línea LECCIÓN de cada entrega. Tú decides: "
                      "«flujo.cmd leccion-aprobar <n>» la pasa a las instrucciones base (config/instrucciones/base.md) "
                      "y «flujo.cmd leccion-descartar <n>» la descarta.\n\n")


RE_LECCION = re.compile(r"^- \[( |x|-)\] (\S+) · (\S+) · ([^:]+): (.+)$")


def _lecciones(datos):
    path = os.path.join(datos, "LECCIONES.md")
    try:
        with open(path, encoding="utf-8") as f:
            lineas = f.read().splitlines()
    except OSError:
        lineas = []
    return path, lineas


def anotar_leccion(datos, texto, tarea, ejecutor):
    path, lineas = _lecciones(datos)
    if any(texto in x for x in lineas):
        return  # ya está (otro intento la repitió)
    with open(path, "a", encoding="utf-8") as f:
        if not lineas:
            f.write(CABECERA_LECCIONES)
        f.write(f"- [ ] {datetime.date.today().isoformat()} · {tarea} · {ejecutor}: {texto.replace(chr(10), ' ')}\n")


def listar_lecciones(datos, todas=False):
    """[(n, estado, fecha, tarea, ejecutor, texto)]: n es el número para aprobar o descartar."""
    _, lineas = _lecciones(datos)
    out = []
    for linea in lineas:
        m = RE_LECCION.match(linea)
        if m:
            fila = (len(out) + 1, *m.groups())
            out.append(fila)
    return out if todas else [x for x in out if x[1] == " "]


def decidir_leccion(datos, n, aprobar):
    path, lineas = _lecciones(datos)
    todas = listar_lecciones(datos, todas=True)
    if not 1 <= n <= len(todas) or todas[n - 1][1] != " ":
        raise ValueError(f"no hay una lección pendiente con el número {n} (mira «flujo.cmd lecciones»)")
    _, _, fecha, tarea, ejecutor, texto = todas[n - 1]
    vistas = 0
    for i, linea in enumerate(lineas):
        if RE_LECCION.match(linea):
            vistas += 1
            if vistas == n:
                lineas[i] = linea.replace("- [ ]", "- [x]" if aprobar else "- [-]", 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    if aprobar:
        base = rutas.archivo("config", "instrucciones", "base.md")
        with open(base, "a", encoding="utf-8") as f:
            f.write(f"- {texto} _(de {tarea}, {fecha})_\n")
        return f"Lección {n} aprobada: va en las instrucciones base desde la próxima tarea"
    return f"Lección {n} descartada"
