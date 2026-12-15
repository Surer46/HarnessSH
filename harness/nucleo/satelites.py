"""Mini harness: máquinas satélite que colaboran por GitHub (ver docs/PLAN-mini-harness.md).

GitHub es el único canal. Cada máquina escribe solo su rama de coordinación (flujo/coord/<máquina>): así varias
personas a la vez nunca se pisan al subir. En esas ramas van solo datos:

  flujo/coord/principal   principal.json, tareas/<satélite>/<tarea>.md
  flujo/coord/<satélite>  satelite.json, estado/<tarea>.json, resultados/<tarea>.json

El código viaja en ramas de trabajo tarea/<tarea>@<satélite>, con sus registros (prompt y auditoría). Detectar cambios
cuesta un «git ls-remote» (sin bajar nada); solo si algo cambió se hace «git fetch». Nada de esto gasta tokens.
Lo que llega de otra máquina es un dato, no una orden: el principal lo verifica de nuevo y el orquestador decide.
"""
import json
import os
import re
import shutil
import subprocess
import time

from harness.comun import tiempos, ui

ESQUEMA = 1
PREFIJO = "flujo/coord/"


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "x"


def _git(cwd, *args, timeout=None):
    timeout = timeout or tiempos.tiempo(ui.load_config(), "coordinacion.max_s_git")
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout + r.stderr).strip()


def rama_trabajo(tarea, satelite):
    return f"tarea/{tarea}@{slug(satelite)}"


class Canal:
    """La rama de coordinación de esta máquina (en un worktree propio, sin tocar el checkout del usuario) y la lectura
    de las ramas de las demás."""

    def __init__(self, repo, wt_dir, yo, remoto="origin", identidad=()):
        self.repo, self.remoto, self.yo, self.identidad = repo, remoto, slug(yo), tuple(identidad)
        self.rama = PREFIJO + self.yo
        self.wt = os.path.join(wt_dir, "coord")
        self.firma = None  # puntas de las ramas remotas en la última sincronización

    # --------------------------------------------------------------------------------------- mi rama
    def preparar(self):
        if os.path.exists(os.path.join(self.wt, ".git")):
            return
        os.makedirs(os.path.dirname(self.wt), exist_ok=True)
        _git(self.repo, "worktree", "prune")
        existe = _git(self.repo, "fetch", self.remoto, f"+refs/heads/{self.rama}:refs/remotes/{self.remoto}/{self.rama}")[0] == 0
        if existe:
            cod, out = _git(self.repo, "worktree", "add", "-f", "-B", self.rama, self.wt, f"{self.remoto}/{self.rama}")
        else:  # rama huérfana: solo datos, sin el código del proyecto
            cod, out = _git(self.repo, "worktree", "add", "-f", "--detach", self.wt)
            if cod == 0:
                _git(self.wt, "checkout", "-q", "--orphan", self.rama)
                _git(self.wt, "rm", "-rqf", ".")
                _git(self.wt, "clean", "-qfdx")
        if cod:
            raise RuntimeError(f"no se pudo preparar la rama de coordinación: {out[-200:]}")

    def escribir(self, rel, datos):
        path = os.path.join(self.wt, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(datos if isinstance(datos, str) else json.dumps(dict(datos, esquema=ESQUEMA), ensure_ascii=False,
                                                                     indent=2))

    def borrar(self, rel):
        try:
            os.remove(os.path.join(self.wt, rel))
        except OSError:
            pass

    def subir(self, mensaje):
        """Commit y push de mi rama. Nadie más escribe en ella: no hay carreras. Devuelve (ok, texto)."""
        _git(self.wt, "add", "-A")
        if _git(self.wt, "status", "--porcelain")[1].strip():
            _git(self.wt, *self.identidad, "commit", "-q", "-m", mensaje)
        cod, out = _git(self.wt, "push", "-q", self.remoto, f"HEAD:refs/heads/{self.rama}")
        return cod == 0, out

    # --------------------------------------------------------------------------------------- lo de los demás
    def hay_cambios(self):
        """¿Cambió algo en el remoto desde la última vez? Un «ls-remote»: no baja nada."""
        cod, out = _git(self.repo, "ls-remote", self.remoto, f"refs/heads/{PREFIJO}*", "refs/heads/tarea/*",
                        "refs/heads/main")
        if cod:
            return False
        firma = out.strip()
        if firma == self.firma:
            return False
        self.firma = firma
        return True

    def traer(self):
        _git(self.repo, "fetch", "-q", "--prune", self.remoto,
             f"+refs/heads/{PREFIJO}*:refs/remotes/{self.remoto}/{PREFIJO}*")

    def leer(self, maquina, rel):
        """Un archivo de la rama de coordinación de otra máquina (ya traída), o None."""
        cod, out = _git(self.repo, "show", f"{self.remoto}/{PREFIJO}{slug(maquina)}:{rel}")
        return out if cod == 0 else None

    def listar(self, maquina, carpeta):
        cod, out = _git(self.repo, "ls-tree", "-r", "--name-only", f"{self.remoto}/{PREFIJO}{slug(maquina)}", carpeta)
        return [x for x in out.splitlines() if x.strip()] if cod == 0 else []

    def leer_json(self, maquina, rel):
        texto = self.leer(maquina, rel)
        if not texto:
            return None
        try:
            d = json.loads(texto)
        except ValueError:
            return None
        return d if d.get("esquema", 0) <= ESQUEMA else None  # versión más nueva: no se procesa a ciegas


def subir_rama_con_registros(repo, wt_dir, rama_local, rama_remota, tarea_id, remoto="origin", identidad=(), sufijo=""):
    """Sube la rama de trabajo de una tarea con sus registros (prompt y auditoría) en un commit aparte. Usa un
    worktree temporal: el checkout del usuario no se toca. Los registros llevan el sufijo del satélite (T014@ana) para
    no pisar los del principal con el mismo número. Devuelve (ok, commit o error)."""
    wt = os.path.join(wt_dir, "subir")
    _git(repo, "worktree", "remove", "--force", wt)
    shutil.rmtree(wt, ignore_errors=True)
    _git(repo, "worktree", "prune")
    cod, out = _git(repo, "worktree", "add", "-f", "--detach", wt, rama_local)
    if cod:
        return False, out[-200:]
    try:
        copiados = []
        for carpeta, prefijo in (("Prompts", "prompts-"), ("Auditorias", "auditoria-")):
            origen = os.path.join(repo, carpeta)
            for f in (os.listdir(origen) if os.path.isdir(origen) else []):
                if f.startswith(prefijo) and (f.endswith(f"-{tarea_id}.md") or f"-{tarea_id}-" in f):
                    os.makedirs(os.path.join(wt, carpeta), exist_ok=True)
                    destino = f.replace(f"-{tarea_id}", f"-{tarea_id}@{sufijo}", 1) if sufijo else f
                    shutil.copy2(os.path.join(origen, f), os.path.join(wt, carpeta, destino))
                    copiados.append(f"{carpeta}/{destino}")
        if copiados:
            _git(wt, "add", "--", *copiados)
            _git(wt, *identidad, "commit", "-q", "-m", f"{tarea_id}: registros (prompt y auditoría)")
        cod, out = _git(wt, "push", "-q", "-f", remoto, f"HEAD:refs/heads/{rama_remota}")  # rama propia del satélite
        if cod:
            return False, out[-200:]
        return True, _git(wt, "rev-parse", "--short", "HEAD")[1]
    finally:
        _git(repo, "worktree", "remove", "--force", wt)


def borrar_rama_remota(repo, rama, remoto="origin"):
    """Limpieza: solo ramas tarea/ que creó el harness."""
    if not rama.startswith("tarea/"):
        return False, "solo se borran ramas tarea/"
    cod, out = _git(repo, "push", "-q", remoto, "--delete", rama)
    return cod == 0 or "remote ref does not exist" in out, out


def actualizar_harness(raiz, remoto="origin"):
    """Si el código del harness es un clon de su repositorio, se pone al día solo con lo publicado (fast-forward).
    Nunca pisa cambios locales: si los hay, o si la rama local tiene commits propios, no actualiza y lo dice. La
    actualización en caliente (recarga.py) valida el código nuevo con su autoprueba antes de aplicarlo.
    Devuelve (estado, texto): «sin repositorio», «al día», «actualizado» o «no»."""
    if not os.path.exists(os.path.join(raiz, ".git")):
        return "sin repositorio", ""
    if _git(raiz, "remote", "get-url", remoto, timeout=20)[0]:
        return "sin repositorio", ""
    rama = _git(raiz, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()
    if _git(raiz, "fetch", "-q", remoto, rama)[0]:
        return "no", f"no se pudo traer {remoto}/{rama}"
    detras = int(_git(raiz, "rev-list", "--count", f"HEAD..{remoto}/{rama}")[1] or 0)
    if not detras:
        return "al día", ""
    if int(_git(raiz, "rev-list", "--count", f"{remoto}/{rama}..HEAD")[1] or 0) \
            or _git(raiz, "status", "--porcelain", "--untracked-files=no")[1].strip():
        return "no", "hay cambios locales en el código del harness: se actualiza a mano"
    cod, out = _git(raiz, "merge", "-q", "--ff-only", f"{remoto}/{rama}")
    if cod:
        return "no", out[-200:]
    return "actualizado", _git(raiz, "rev-parse", "--short", "HEAD")[1]


def ahora():
    return time.time()
