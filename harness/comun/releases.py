r"""Actualizaciones de la copia portátil desde las versiones publicadas en GitHub (GitHub Releases).

config.json -> "harness": {"releases": "dueño/HiveAI"}   el repositorio donde se publican (sin esto, no se busca nada)
                          "prerelease": false            también las versiones de prueba
                          "buscar": true                 la interfaz mira una vez al día si hay una nueva y avisa

  flujo.cmd actualizar             dice si hay una versión nueva y qué trae
  flujo.cmd actualizar --instalar  la instala
  flujo.cmd actualizar --volver    vuelve a la versión anterior (la que guardó la última instalación)
  (en la interfaz, tecla u)

Instalar no toca los datos del proyecto (config.json, ajustes/, la base, LECCIONES.md...): el ZIP no los trae. Antes de cambiar
nada se comprueba la descarga (su huella sha256, si GitHub la da), que el ZIP traiga el harness de esa versión y que arranque
(la autoprueba, en una carpeta aparte). Los archivos que se reemplazan se guardan en respaldos-harness/<versión>. Lo que esté
corriendo sigue: la actualización en caliente lo retoma. No sirve para una copia que es un clon de git: esa se actualiza con git.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from harness.comun import rutas, ui

API = "https://api.github.com"
HOSTS = ("api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
RE_ZIP = re.compile(r"^HiveAI-(\d+(?:\.\d+)*)\.zip$")
CODIGO = ("harness", "docs", "config", "pruebas")  # lo que trae el ZIP además de los archivos sueltos
RESPALDOS = "respaldos-harness"


def version(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def _api():
    return (os.environ.get("FLUJO_GITHUB_API") or API).rstrip("/")


def _permitido(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    propio = (urllib.parse.urlsplit(_api()).hostname or "").lower()
    return host == propio or host in HOSTS


def _pedir(url, aceptar="application/vnd.github+json", limite=60 * 2**20):
    if not _permitido(url):
        raise ValueError(f"no se descarga de {url}: solo de GitHub")
    req = urllib.request.Request(url, headers={"Accept": aceptar, "User-Agent": f"HiveAI/{ui.VERSION}",
                                               "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if not _permitido(r.geturl()):
                raise ValueError(f"GitHub redirigió a {r.geturl()}: no se descarga de ahí")
            datos = r.read(limite + 1)
    except urllib.error.HTTPError as e:
        raise ValueError({404: "no hay versiones publicadas (o el repositorio no existe o es privado)",
                          403: "GitHub limita las consultas sin cuenta: prueba en un rato"}.get(e.code, f"GitHub respondió {e.code}"))
    except (urllib.error.URLError, OSError) as e:
        raise ValueError(f"no se pudo hablar con GitHub: {getattr(e, 'reason', e)}")
    if len(datos) > limite:
        raise ValueError("la descarga es demasiado grande para ser el harness")
    return datos


def repositorio(cfg):
    r = ((cfg.get("harness") or {}).get("releases") or "").strip().strip("/")
    r = re.sub(r"^https?://github\.com/", "", r).removesuffix(".git")
    return r if re.fullmatch(r"[\w.-]+/[\w.-]+", r) else ""


def ultima(cfg):
    """{"version", "nombre", "notas", "zip", "tamano", "sha256", "pagina"} de la última versión publicada."""
    repo = repositorio(cfg)
    if not repo:
        raise ValueError("falta «harness.releases» en config.json: el repositorio, como «dueño/HiveAI»")
    if (cfg.get("harness") or {}).get("prerelease"):
        lista = json.loads(_pedir(f"{_api()}/repos/{repo}/releases?per_page=20"))
        r = next((x for x in lista if not x.get("draft")), None)
        if r is None:
            raise ValueError("no hay versiones publicadas")
    else:
        r = json.loads(_pedir(f"{_api()}/repos/{repo}/releases/latest"))
    asset = next((a for a in r.get("assets") or [] if RE_ZIP.match(a.get("name") or "")), None)
    if not asset:
        raise ValueError(f"la versión {r.get('tag_name')} no trae un HiveAI-<versión>.zip")
    digest = asset.get("digest") or ""
    return {"version": RE_ZIP.match(asset["name"])[1], "nombre": r.get("name") or r.get("tag_name") or "",
            "notas": (r.get("body") or "").strip(), "zip": asset["browser_download_url"], "tamano": asset.get("size") or 0,
            "sha256": digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else "", "pagina": r.get("html_url") or ""}


def hay_nueva(cfg):
    """La última si es más nueva que esta copia, o None."""
    u = ultima(cfg)
    return u if version(u["version"]) > version(ui.VERSION) else None


# ----------------------------------------------------------------------------------------------- instalar
def _portatil():
    raiz = rutas.RAIZ
    if os.path.exists(os.path.join(raiz, ".git")):
        raise ValueError(f"{raiz} es un clon de git: se actualiza con «git pull» (o solo, con «harness.auto»)")
    if not os.path.exists(os.path.join(raiz, ".portatil")):
        raise ValueError(f"{raiz} no es una copia portátil (le falta .portatil): no se reemplaza")
    return raiz


def _revisar_zip(datos, esperada):
    """{ruta dentro de la copia: bytes}. Lanza ValueError si no es el harness de esa versión."""
    try:
        z = zipfile.ZipFile(io.BytesIO(datos))
    except zipfile.BadZipFile:
        raise ValueError("la descarga no es un ZIP válido")
    out = {}
    for n in z.namelist():
        if n.endswith("/"):
            continue
        rel = n.removeprefix("flujo/")
        partes = rel.replace("\\", "/").split("/")
        if not n.startswith("flujo/") or ".." in partes or os.path.isabs(rel) or ":" in rel:
            raise ValueError(f"el ZIP trae una ruta que no es del harness: {n}")
        if not (partes[0] in CODIGO or (len(partes) == 1 and rel in ("flujo.py", "README.md", "flujo.cmd", ".portatil"))):
            raise ValueError(f"el ZIP trae algo que no es código del harness: {n}")
        out[rel] = z.read(n)
    texto = out.get("harness/comun/ui.py", b"").decode("utf-8", "replace")
    m = re.search(r'^VERSION = "([^"]+)"', texto, re.M)
    if "flujo.py" not in out or not m or version(m[1]) != version(esperada):
        raise ValueError(f"el ZIP no trae el harness {esperada}")
    return out


def _autoprueba(archivos, datos_proyecto):
    """Arranca el harness nuevo en una carpeta aparte, con los datos del proyecto, sin tocar la cola. (ok, texto)."""
    carpeta = os.path.join(datos_proyecto, "estado", "actualizacion")
    shutil.rmtree(carpeta, ignore_errors=True)
    for rel, b in archivos.items():
        p = os.path.join(carpeta, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b)
    env = dict(os.environ, FLUJO_DATOS=datos_proyecto, PYTHONPATH=carpeta, PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run([os.sys.executable, "-m", "harness.interfaz.app", "--autoprueba"], cwd=carpeta, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        return r.returncode == 0, " | ".join((r.stderr or r.stdout).strip().splitlines()[-3:])
    except subprocess.TimeoutExpired:
        return False, "la autoprueba no terminó en 3 minutos"
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


def _reemplazar(destino, b):
    if os.path.exists(destino):
        with open(destino, "rb") as f:
            if f.read() == b:
                return False
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    with open(destino + ".nuevo", "wb") as f:
        f.write(b)
    ui.reemplazar(destino + ".nuevo", destino)
    return True


def _aplicar(raiz, archivos, guardar_en):
    """Guarda lo que se va a cambiar y lo reemplaza, archivo por archivo y de una vez cada uno. Devuelve cuántos cambió."""
    cambiados = 0
    for rel, b in sorted(archivos.items()):
        if rel in ("flujo.cmd", ".portatil"):  # el lanzador del proyecto puede tener una línea propia
            continue
        destino = os.path.join(raiz, rel)
        if os.path.exists(destino):
            copia = os.path.join(guardar_en, rel)
            os.makedirs(os.path.dirname(copia), exist_ok=True)
            shutil.copy2(destino, copia)
        cambiados += _reemplazar(destino, b)
    with open(os.path.join(raiz, ".portatil"), "w", encoding="utf-8") as f:
        f.write(f"flujo {archivos['harness/comun/ui.py'].decode('utf-8').split('VERSION = \"')[1].split('\"')[0]}\n")
    return cambiados


def instalar(cfg, datos_proyecto, avisar=print):
    """Descarga, comprueba e instala la última versión. Devuelve un texto."""
    raiz = _portatil()
    u = hay_nueva(cfg)
    if not u:
        return f"Ya tienes la última versión ({ui.VERSION})"
    avisar(f"Descargando HiveAI {u['version']}…")
    datos = _pedir(u["zip"], "application/octet-stream")
    huella = hashlib.sha256(datos).hexdigest()
    if u["sha256"] and huella != u["sha256"]:
        raise ValueError("la descarga no coincide con la huella que publica GitHub: no se instala")
    archivos = _revisar_zip(datos, u["version"])
    avisar("Probando que arranque…")
    ok, texto = _autoprueba(archivos, datos_proyecto)
    if not ok:
        raise ValueError(f"la versión {u['version']} no arranca con este proyecto ({texto}): no se instala")
    guardar_en = os.path.join(raiz, RESPALDOS, f"{ui.VERSION}-{time.strftime('%Y%m%d-%H%M%S')}")
    n = _aplicar(raiz, archivos, guardar_en)
    return (f"HiveAI {u['version']} instalada ({n} archivo(s) nuevos o cambiados"
            + ("" if u["sha256"] else "; GitHub no dio la huella de la descarga, así que no se pudo comparar") + "). "
            f"La anterior quedó en {guardar_en}. La interfaz se reinicia sola y lo que corre sigue.")


def volver(datos_proyecto):
    """Repone la versión que guardó la última instalación."""
    raiz = _portatil()
    carpeta = os.path.join(raiz, RESPALDOS)
    previas = sorted(os.listdir(carpeta), key=lambda x: os.path.getmtime(os.path.join(carpeta, x))) if os.path.isdir(carpeta) else []
    if not previas:
        raise ValueError("no hay una versión anterior guardada")
    origen = os.path.join(carpeta, previas[-1])
    archivos = {}
    for d, _, fs in os.walk(origen):
        for f in fs:
            p = os.path.join(d, f)
            with open(p, "rb") as h:
                archivos[os.path.relpath(p, origen).replace(os.sep, "/")] = h.read()
    if "harness/comun/ui.py" not in archivos:
        raise ValueError(f"{origen} no está completa: repónla a mano")
    n = sum(_reemplazar(os.path.join(raiz, rel), b) for rel, b in archivos.items())
    anterior = archivos["harness/comun/ui.py"].decode("utf-8").split('VERSION = "')[1].split('"')[0]
    with open(os.path.join(raiz, ".portatil"), "w", encoding="utf-8") as f:
        f.write(f"flujo {anterior}\n")
    shutil.rmtree(origen, ignore_errors=True)
    return f"De vuelta en HiveAI {anterior} ({n} archivo(s) repuestos). La interfaz se reinicia sola."


def describir(cfg):
    """Lo que dice «flujo.cmd actualizar»."""
    u = ultima(cfg)
    if version(u["version"]) <= version(ui.VERSION):
        return f"Tienes la última versión ({ui.VERSION}) de {repositorio(cfg)}."
    notas = "\n".join("  " + x for x in u["notas"].splitlines()[:40])
    return (f"Hay una versión nueva: {u['version']} (tienes {ui.VERSION}) · {u['pagina']}\n{notas}\n"
            "«flujo.cmd actualizar --instalar» la instala (o la tecla u en la interfaz).")


# ----------------------------------------------------------------------------------------------- publicar (quien mantiene HiveAI)
def publicar_version(cfg, zip_path, notas=""):
    """Crea la versión en GitHub con su ZIP, con «gh» (y la cuenta con la que ya iniciaste sesión en él)."""
    repo = repositorio(cfg)
    if not repo:
        raise ValueError("falta «harness.releases» en config.json")
    if not shutil.which("gh"):
        raise ValueError("hace falta la CLI de GitHub («gh») con la sesión iniciada")
    v = RE_ZIP.match(os.path.basename(zip_path))
    if not v:
        raise ValueError(f"{zip_path} no se llama HiveAI-<versión>.zip")
    orden = ["gh", "release", "create", f"v{v[1]}", zip_path, "--repo", repo, "--title", f"HiveAI {v[1]}"]
    orden += ["--notes-file", notas] if notas else ["--generate-notes"]
    r = subprocess.run(orden, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise ValueError((r.stderr or r.stdout).strip()[-400:])
    return r.stdout.strip()
