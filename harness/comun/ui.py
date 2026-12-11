"""Estilo común de las herramientas de flujo: paleta azul, cajas, indicadores de carga.

Reutilizable en otros proyectos: se reparte como un ZIP portátil («flujo.cmd empaquetar») que se extrae dentro del
proyecto; o, con el código en un solo lugar, cada proyecto con su carpeta de datos (FLUJO_DATOS).
"""
import json
import os
import re
import sys

from harness.comun import rutas  # noqa: E402

HERE = rutas.RAIZ  # carpeta del código del harness (donde está flujo.py), compartida por todos los proyectos
# Datos del proyecto (config.json, tasks.js, estado/, logs/, uso-*.csv). Por omisión, junto al código; para otro
# proyecto, la carpeta que diga la variable FLUJO_DATOS (la prepara «dispatch.py nuevo-proyecto»).
DATOS = os.path.abspath(os.environ.get("FLUJO_DATOS") or HERE)
VERSION = "2.0.0"
# Copia portátil (extraída de un ZIP): lleva el archivo .portatil y crea su configuración sola al primer uso.
PORTATIL = os.path.exists(os.path.join(HERE, ".portatil"))

# Valores base de un proyecto nuevo (si ya hay otro proyecto configurado, «nuevo-proyecto» copia los suyos).
PLANTILLA = {
    "cli_por_omision": "gemini",
    "ejecutores": {
        "gemini": {"exe": "agy", "modelo": "gemini-4-neon-medium", "nombre": "Gemini 4 Neon"},
        "claude": {"exe": "claude", "modelo": "sonnet", "esfuerzo": "medium", "nombre": "Claude Code",
                   "permitidos": []},
    },
    # Neutral a propósito: cada orquestador define los comandos según el lenguaje y las herramientas del proyecto.
    "verificacion": {"path_extra": [], "candado": "", "ocupado": [], "variantes": [],
                     "compilar": [], "pruebas": [], "interfaz": [], "sin_tocar_s": 210},
    "horario": {"cierre_desde": "02:45", "todo_detenido": "03:00", "red_seguridad_hasta": "06:00",
                "nota": "Desde cierre_desde no se inicia nada nuevo y se crea estado/PAUSA. Lo que esté en curso "
                        "termina ordenadamente. Se reanuda solo cuando el usuario lo indica (tablero reanudar)."},
    "estilo_ejecutores": "caveman",
}

# Estilos de respuesta que ejecutor.py antepone al prompt. «estilo_ejecutores» en config.json (o «estilo» en un
# ejecutor) es uno de estos nombres, un texto propio, o "" para ninguno.
ESTILOS = {
    "caveman": ("Modo caveman durante todo el bloque: si tienes la skill «caveman», úsala. Si no la tienes: respuestas "
                "cortas, lo esencial primero, sin relleno ni cortesías, conservando todo dato técnico (rutas, "
                "comandos, números, errores, resultados de pruebas). Aplica solo a tus mensajes y a la entrega; el "
                "código, los comentarios, la documentación y los textos de la aplicación van con su redacción normal."),
}


def texto_estilo(cfg, conf_ejecutor):
    """La instrucción de estilo para un ejecutor: la suya («estilo») o la general («estilo_ejecutores»)."""
    estilo = conf_ejecutor.get("estilo", cfg.get("estilo_ejecutores", ""))
    return ESTILOS.get(estilo, estilo).strip()


NOTA_VERIFICACION = ("Definir cómo se compila (si el lenguaje lo necesita), cómo corren las pruebas automáticas y "
                     "cómo se lanza una prueba de interfaz, según el proyecto (ver «Pruebas y verificación» en "
                     "flujo-autonomo.md), y borrar esta nota.")
# Nombres anteriores (de cuando la plantilla era de CMake/CTest), que se siguen aceptando.
ALIAS_VERIFICACION = {"dirs": "variantes", "ctest": "pruebas", "gui": "interfaz"}


def verificacion(cfg):
    """La sección «verificacion» de config.json con los nombres actuales (acepta los anteriores)."""
    ver = dict(cfg.get("verificacion") or {})
    for viejo, nuevo in ALIAS_VERIFICACION.items():
        if viejo in ver:
            ver.setdefault(nuevo, ver.pop(viejo))
    return ver


def buscar_repo(desde):
    """La carpeta del repo del proyecto: la primera, subiendo desde `desde`, que tenga .git; si no hay, `desde`."""
    actual = os.path.abspath(desde)
    while True:
        if os.path.exists(os.path.join(actual, ".git")):
            return actual
        padre = os.path.dirname(actual)
        if padre == actual:
            return os.path.abspath(desde)
        actual = padre


def excluir_de_git(repo, carpeta):
    """Agrega la carpeta del harness a .git/info/exclude del repo (solo local; no cambia .gitignore ni se sube).
    Devuelve la línea agregada, o "" si no hacía falta o no se pudo."""
    gitdir = os.path.join(repo, ".git")
    if not os.path.isdir(gitdir):
        return ""
    rel = os.path.relpath(carpeta, repo).replace("\\", "/")
    if rel.startswith(".."):
        return ""  # el harness está fuera del repo: nada que excluir
    linea = f"/{rel}/"
    path = os.path.join(gitdir, "info", "exclude")
    try:
        actual = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        if linea in actual.split():
            return ""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(("" if actual.endswith("\n") or not actual else "\n")
                    + "# harness de flujo autónomo (fuera del repo)\n" + linea + "\n")
        return linea
    except OSError:
        return ""


def primera_vez():
    """Copia portátil sin config.json: lo crea con la plantilla, el proyecto y su repo detectados desde la carpeta
    donde se extrajo, y saca la carpeta del harness de git. Devuelve un aviso para mostrar, o ""."""
    path = os.path.join(DATOS, "config.json")
    if not PORTATIL or DATOS != HERE or os.path.exists(path):
        return ""
    proyecto = os.path.dirname(HERE)
    repo = buscar_repo(proyecto)
    cfg = {"proyecto": os.path.basename(repo) or "Proyecto", "subtitulo": "orquestación de bloques", "repo": repo}
    cfg.update(json.loads(json.dumps(PLANTILLA)))
    cfg["verificacion"]["_nota"] = NOTA_VERIFICACION
    for sub in ("estado", "logs"):
        os.makedirs(os.path.join(DATOS, sub), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    excl = excluir_de_git(repo, HERE)
    return (f"Primera vez: config.json creado para «{cfg['proyecto']}» (repo {repo})."
            + (f" La carpeta del harness quedó fuera de git ({excl} en .git/info/exclude)." if excl else ""))


def rgb(h):
    h = h.lstrip("#")
    return f"\033[38;2;{int(h[0:2], 16)};{int(h[2:4], 16)};{int(h[4:6], 16)}m"


RESET, BOLD = "\033[0m", "\033[1m"

# Paleta azul (Tailwind blue/slate). Se puede sobrescribir en config.json -> "paleta".
PALETA = {
    "marca": "#3B82F6",      # azul principal
    "marca_clara": "#93C5FD",
    "marca_oscura": "#1D4ED8",
    "texto": "#E2E8F0",
    "tenue": "#64748B",
    "borde": "#1E40AF",
    "ia": "#C4B5FD",
    "aqua": "#5EEAD4",       # aqua: leer y buscar
    "cielo": "#38BDF8",      # azul cielo: comandos
    "indigo": "#A5B4FC",     # índigo: editar y escribir
    # "ia" (violeta claro, arriba): dónde corre la IA, modelo y esfuerzo
    "ok": "#34D399",
    "aviso": "#FBBF24",
    "error": "#F87171",
}

# Indicadores elegidos por el usuario (2026-11-30): rombo = pensando, arco = comando en curso.
SPIN_PENSANDO = list("◇◈◆◈")
SPIN_COMANDO = list("◜◠◝◞◡◟")
SPIN_PASO = {"pensando": 0.15, "comando": 0.10}


LANZADOR = """@echo off
rem Harness de flujo autonomo. Datos de este proyecto: esta carpeta. Codigo: {codigo}
rem Uso: flujo.cmd [tablero|ejecutor|verificar|pruebas] [opciones]   (sin nada abre el tablero)
setlocal
set "FLUJO_DATOS=%~dp0."
python "{codigo}\\flujo.py" %*
"""


LANZADOR_PORTATIL = """@echo off
rem Harness de flujo autonomo (copia portatil). Codigo y datos: esta carpeta.
rem Uso: flujo.cmd [tablero|ejecutor|verificar|pruebas|empaquetar] [opciones]   (sin nada abre el tablero)
setlocal
set "FLUJO_DATOS=%~dp0."
set "PY=python"
where python >nul 2>nul || set "PY=py -3"
%PY% "%~dp0flujo.py" %*
"""


def escribir_lanzador(carpeta):
    """Crea <carpeta>/flujo.cmd, que fija FLUJO_DATOS a esa carpeta solo para el comando y llama al código."""
    path = os.path.join(carpeta, "flujo.cmd")
    with open(path, "w", encoding="ascii", newline="\r\n") as f:
        f.write(LANZADOR.format(codigo=HERE))
    return path


_avisado = False


def load_config():
    global _avisado
    cfg = {"proyecto": "Proyecto", "subtitulo": "flujo de trabajo"}
    path = os.path.join(DATOS, "config.json")
    aviso = primera_vez()
    if aviso:
        sys.stderr.write(aviso + " Siguiente: «flujo.cmd tablero revisar».\n")
    if not os.path.exists(path) and not _avisado and "nuevo-proyecto" not in sys.argv:
        _avisado = True
        sys.stderr.write(f"Sin datos de proyecto en {DATOS}: usa el flujo.cmd de la carpeta del proyecto "
                         "(o $env:FLUJO_DATOS) o créala con «flujo.py tablero nuevo-proyecto».\n")
    try:
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    PALETA.update(cfg.get("paleta", {}))
    return cfg


def c(name):
    return rgb(PALETA[name])


def init_terminal():
    if os.name == "nt":
        os.system("")  # activa ANSI en la consola de Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


_ANSI = re.compile(r"\033\[[0-9;?]*[A-Za-z]")


def visible_len(s):
    return len(_ANSI.sub("", s))


def pad(s, width):
    return s + " " * max(0, width - visible_len(s))


def spinner(kind, t):
    kind = kind if kind in SPIN_PASO else "pensando"
    frames = SPIN_PENSANDO if kind == "pensando" else SPIN_COMANDO
    return frames[int(t / SPIN_PASO[kind]) % len(frames)]


def box(lines, width, title="", color="borde"):
    """Caja de esquinas redondeadas. `lines` ya puede traer colores."""
    b = c(color)
    inner = width - 4
    head = f"{b}╭─{RESET}" + (f" {BOLD}{c('marca')}{title}{RESET} " if title else "")
    fill = width - 1 - visible_len(head)
    top = head + f"{b}{'─' * max(0, fill)}╮{RESET}"
    out = [top]
    for ln in lines:
        out.append(f"{b}│{RESET} {pad(ln, inner)} {b}│{RESET}")
    out.append(f"{b}╰{'─' * (width - 2)}╯{RESET}")
    return out


def wrap(text, width):
    """Parte el texto en renglones de `width` columnas visibles. Una palabra más larga que el renglón (una ruta, por
    ejemplo) se corta en pedazos si no trae colores; si los trae, se deja entera para no partir un código ANSI."""
    width = max(1, width)
    words = []
    for w in str(text).split():
        if visible_len(w) > width and not _ANSI.search(w):
            words += [w[i:i + width] for i in range(0, len(w), width)]
        else:
            words.append(w)
    line, out = "", []
    for w in words:
        if line and visible_len(line) + visible_len(w) + 1 > width:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}" if line else w
    if line:
        out.append(line)
    return out or [""]



def reemplazar(tmp, destino, obligatorio=True):
    """os.replace con reintentos: en Windows falla con «Acceso denegado» si otro proceso (el tablero) tiene abierto el
    destino justo en ese instante. Si no es obligatorio (archivos de progreso en vivo), se omite esa escritura."""
    import time
    for intento in range(40):  # hasta ~2 s
        try:
            os.replace(tmp, destino)
            return True
        except PermissionError:
            time.sleep(0.05)
    if obligatorio:
        os.replace(tmp, destino)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return False


def wrap_por_partes(text, width, sep=" · "):
    """Como wrap, pero corta entre las partes separadas por « · » (sin partir una parte si cabe en un renglón)."""
    out, line = [], ""
    for parte in str(text).split(sep):
        prueba = f"{line}{sep}{parte}" if line else parte
        if visible_len(prueba) <= width:
            line = prueba
            continue
        if line:
            out.append(line)
        piezas = wrap(parte, width)
        out += piezas[:-1]
        line = piezas[-1]
    if line:
        out.append(line)
    return out or [""]


PAUSA = os.path.join(DATOS, "estado", "PAUSA")


def en_cierre(cfg, ahora=None):
    """True entre cierre_desde y red_seguridad_hasta (red de seguridad por si nadie creó la pausa)."""
    import datetime
    h = cfg.get("horario") or {}
    ini, fin = h.get("cierre_desde"), h.get("red_seguridad_hasta")
    if not ini or not fin:
        return False
    ahora = (ahora or datetime.datetime.now()).strftime("%H:%M")
    return (ini <= ahora < fin) if ini < fin else (ahora >= ini or ahora < fin)


def hora_de_detener(cfg, ahora=None):
    """True entre todo_detenido y red_seguridad_hasta (03:00 a 06:00), salvo tiempo extra: lo que siga corriendo se
    detiene de forma limpia."""
    import datetime
    h = cfg.get("horario") or {}
    ini, fin = h.get("todo_detenido"), h.get("red_seguridad_hasta")
    if not ini or not fin or extension_activa():
        return False
    ahora = (ahora or datetime.datetime.now()).strftime("%H:%M")
    return (ini <= ahora < fin) if ini < fin else (ahora >= ini or ahora < fin)


def motivo_para_detener(cfg, archivo):
    """Por qué hay que detener un turno o una batería ya en curso, o "" si sigue. `archivo` es su estado/<x>.detener,
    que crea «dispatch.py detener <x>»."""
    if os.path.exists(archivo):
        try:
            with open(archivo, encoding="utf-8") as f:
                return f.read().strip() or "pedido del orquestador"
        except OSError:
            return "pedido del orquestador"
    if hora_de_detener(cfg):
        return f"horario: a las {(cfg.get('horario') or {}).get('todo_detenido')} todo debe estar detenido"
    return ""


def matar_arbol(proc):
    """Detiene un proceso y los que lanzó (en Windows, taskkill /T): un comando que dejó corriendo la IA no queda suelto."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        import subprocess
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()


def pausar(motivo):
    import datetime
    os.makedirs(os.path.dirname(PAUSA), exist_ok=True)
    if not os.path.exists(PAUSA):
        with open(PAUSA, "w", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M} {motivo}\n")


EXTENSION = os.path.join(DATOS, "estado", "EXTENSION")


def extension_activa():
    """True si el usuario pidió más tiempo esta noche (estado/EXTENSION de hace menos de 24 h).
    El orquestador la crea cuando el usuario dice que hay más tiempo y la borra cuando dice que se finaliza."""
    import time
    try:
        return time.time() - os.path.getmtime(EXTENSION) < 24 * 3600
    except OSError:
        return False


def pausado(cfg, ahora=None):
    """True si el flujo está en pausa. En horario de cierre crea la pausa, salvo que el usuario haya dado
    más tiempo; solo el orquestador la quita, cuando el usuario escribe que se retoma."""
    if en_cierre(cfg, ahora) and not extension_activa():
        pausar("cierre nocturno (02:45)")
    return os.path.exists(PAUSA)


def motivo_pausa():
    try:
        with open(PAUSA, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


# Logo en ASCII de bloques (2 renglones, medios bloques), letra por letra.
FUENTE = {
    "G": ("█▀▀", "█▄█"), "E": ("█▀▀", "██▄"), "M": ("█▀▄▀█", "█ ▀ █"), "I": ("█", "█"),
    "N": ("█▄ █", "█ ▀█"), "F": ("█▀▀", "█▀ "), "L": ("█  ", "█▄▄"), "U": ("█ █", "█▄█"),
    "J": ("  █", "█▄█"), "O": ("█▀█", "█▄█"), "C": ("█▀▀", "█▄▄"), "A": ("▄▀█", "█▀█"),
    "D": ("█▀▄", "█▄▀"), "T": ("▀█▀", " █ "), "R": ("█▀█", "█▀▄"), "S": ("█▀", "▄█"),
}
DEGRADADO = ["#1D4ED8", "#2563EB", "#3B82F6", "#38BDF8", "#5EEAD4", "#A5B4FC", "#C4B5FD"]


def banner(palabra):
    """Dos renglones con la palabra en bloques, cada letra en un tono del degradado azul. Ancho visible incluido."""
    arriba, abajo = [], []
    letras = [x for x in palabra.upper() if x in FUENTE]
    for i, ch in enumerate(letras):
        col = rgb(DEGRADADO[round(i * (len(DEGRADADO) - 1) / max(1, len(letras) - 1))])
        a, b = FUENTE[ch]
        arriba.append(col + a + RESET)
        abajo.append(col + b + RESET)
    top, bottom = " ".join(arriba), " ".join(abajo)
    return top, bottom, visible_len(top)
