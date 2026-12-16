"""Actualización en caliente del harness: si cambia su código (o config.json), se valida y se reinicia solo.

- Qué se vigila: los .py del harness (menos pruebas.py) y el config.json del proyecto.
- Antes de aplicar: espera a que los archivos dejen de cambiar (un guardado a medias no cuenta), compila todo y hace
  una autoprueba en otro proceso (importa los módulos y monta la interfaz sin pantalla). Si algo falla, avisa y sigue
  con la versión que ya corre; vuelve a intentar cuando el código cambie otra vez.
- Cómo se aplica: la interfaz (o «flujo.cmd correr») sale con el código REINICIAR y flujo.py la vuelve a lanzar. Los
  ejecutores no se detienen: son otros procesos y el supervisor nuevo los retoma (supervisor.py, «slot:» en la base).

Lo que no se actualiza en caliente:
- flujo.py y flujo.cmd (el lanzador que hace el reinicio): rigen la próxima vez que se abra el harness.
- Un turno o una verificación que ya corre sigue con el código con el que empezó; el siguiente usa el nuevo.
- Dependencias nuevas (pip) o una base con un esquema más nuevo que el código: la autoprueba lo detecta y no aplica.
"""
import glob
import os
import subprocess
import time

from harness.comun import configuracion, rutas

REINICIAR = 75            # código de salida con el que la interfaz o «correr» piden ser relanzados
ESTABLE_S = 1.5           # segundos sin cambios antes de validar


def archivos(datos):
    """Los .py del paquete harness/ (todas sus carpetas) y el config.json del proyecto."""
    out = glob.glob(os.path.join(rutas.PAQUETE, "**", "*.py"), recursive=True)
    return sorted(out + [x for x in configuracion.archivos(datos) if os.path.exists(x)])


def huella(rutas):
    h = {}
    for p in rutas:
        try:
            st = os.stat(p)
            h[p] = (st.st_mtime_ns, st.st_size)
        except OSError:
            h[p] = None
    return h


class Vigilante:
    def __init__(self, datos):
        self.datos = datos
        self.base = huella(archivos(datos))
        self.visto = dict(self.base)
        self.desde = 0.0
        self.rechazado = None     # huella que ya se validó y falló (no se repite hasta otro cambio)

    def cambiados(self, h=None):
        h = h or huella(archivos(self.datos))
        return sorted(os.path.basename(p) for p in set(h) | set(self.base) if h.get(p) != self.base.get(p))

    def revisar(self, ahora=None):
        """None si no hay nada que hacer; ("listo", archivos) si hay código nuevo válido; ("error", texto) si no."""
        ahora = ahora or time.time()
        h = huella(archivos(self.datos))
        if h == self.base:
            return None
        if h != self.visto:          # sigue cambiando: esperar a que se asiente
            self.visto, self.desde = h, ahora
            return None
        if ahora - self.desde < ESTABLE_S or h == self.rechazado:
            return None
        ok, texto = validar(self.datos)
        if ok:
            return ("listo", self.cambiados(h))
        self.rechazado = h
        return ("error", texto)


def validar(datos, timeout=90):
    """Compila todo y corre la autoprueba de app.py en otro proceso, con el código tal como está en disco."""
    for p in archivos(datos):
        try:
            with open(p, encoding="utf-8") as f:
                texto = f.read()
            if p.endswith(".py"):
                compile(texto, p, "exec")
        except (OSError, SyntaxError, ValueError) as e:
            return False, f"{os.path.basename(p)}: {type(e).__name__}: {e}"
    errores = configuracion.cargar(datos)["_errores"]
    if errores:
        return False, " | ".join(f"{a}: {t}" for a, t in errores)[:600]
    env = dict(os.environ, FLUJO_DATOS=datos, PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run(rutas.comando("app", "--autoprueba"), cwd=rutas.RAIZ, env=rutas.entorno(env),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "la autoprueba no terminó a tiempo"
    if r.returncode != 0:
        lineas = (r.stderr or r.stdout).strip().splitlines()
        return False, " | ".join(lineas[-3:])[:400] or f"autoprueba con código {r.returncode}"
    return True, ""
