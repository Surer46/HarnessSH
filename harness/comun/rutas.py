"""Dónde está cada cosa del harness y cómo se lanza cada parte en otro proceso.

El harness es un paquete (harness/) dentro de la carpeta del código (RAIZ, donde está flujo.py). Las partes que corren
en su propio proceso (un turno, una verificación, la interfaz) se lanzan como módulos (python -m harness....) con RAIZ
en PYTHONPATH, así funcionan igual desde cualquier carpeta de trabajo.
"""
import os
import sys

RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
PAQUETE = os.path.join(RAIZ, "harness")
CONFIG = os.path.join(RAIZ, "config")      # archivos que leen las CLIs (reglas, plugins)
DOCS = os.path.join(RAIZ, "docs")

MODULOS = {
    "ejecutor": "harness.ejecutores.ejecutor",
    "verificar": "harness.verificacion.verificar",
    "supervisor": "harness.nucleo.supervisor",
    "app": "harness.interfaz.app",
    "tablero": "harness.legado.dispatch",
    "sesion": "harness.hooks.sesion",
    "aviso-fin": "harness.hooks.avisar_fin",
    "no-parar": "harness.hooks.no_parar",
}


def archivo(*partes):
    return os.path.join(RAIZ, *partes)


def comando(parte, *args):
    """Línea para lanzar una parte del harness en otro proceso (con entorno())."""
    return [sys.executable, "-m", MODULOS.get(parte, parte), *args]


def entorno(base=None, **extra):
    """Variables de entorno para un proceso del harness: RAIZ en PYTHONPATH (para «python -m harness...»)."""
    env = dict(os.environ if base is None else base)
    previo = env.get("PYTHONPATH")
    env["PYTHONPATH"] = RAIZ + (os.pathsep + previo if previo else "")
    env.update({k: str(v) for k, v in extra.items()})
    return env
