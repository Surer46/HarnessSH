"""Publicar en el remoto (GitHub u otro) lo que ya pasó las pruebas, tiene su auditoría y el orquestador aceptó.

Solo si el proyecto lo activó («publicar» en config.json, desde la interfaz con la tecla g) y tiene ese remoto en git.
Nunca toca la carpeta de trabajo del usuario: integra en un worktree propio (<worktrees>/publicar):
  1. trae lo último del remoto (git fetch);
  2. parte de <remoto>/<rama> y une la rama de la tarea (merge --no-ff, con mensaje que nombra la tarea);
     Un conflicto trivial se resuelve solo: en los archivos de «union» (por omisión *.md y *.txt), si en cada choque los
     dos lados solo agregaron renglones en el mismo punto (dos secciones nuevas en DECISIONES.md), se quedan ambos.
     Cualquier otro conflicto no se toca;
  3. si el remoto trae algo que la tarea no tenía (otra tarea integrada mientras tanto), corre otra vez las pruebas del
     proyecto sobre la unión: cada tarea pasó sola, pero la combinación no se había probado. Si fallan, no sube
     («verificar_integracion», activo por omisión);
  4. agrega los registros de la tarea (su prompt y su auditoría) en un commit aparte, si «incluir_registros»;
  5. sube (git push <remoto> HEAD:<rama>). Si el remoto avanzó mientras tanto, lo intenta una vez más.
Un conflicto o un rechazo (credenciales, rama protegida) no se fuerza nunca: se aborta y la tarea pasa a «Para ti».
Las credenciales son las que el usuario ya tenga en git; el harness no las pide ni las guarda.

config.json -> "publicar": {"activo": false, "remoto": "origin", "rama": "main", "incluir_registros": true,
                             "verificar_integracion": true, "union": ["*.md", "*.txt"]}
"""
import glob
import json
import os
import shutil
import subprocess

from harness.comun import rutas, ui

POR_OMISION = {"activo": False, "remoto": "origin", "rama": "main", "incluir_registros": True,
               "verificar_integracion": True, "union": ["*.md", "*.txt"]}


def unir_agregados(texto):
    """Resuelve un archivo con marcas de conflicto en formato diff3 si en cada choque la base está vacía (los dos lados
    solo agregaron renglones): deja lo de un lado y después lo del otro. None si algún choque cambia algo existente."""
    out, parte, actual = [], None, {"nuestro": [], "base": [], "suyo": []}
    for linea in texto.splitlines(keepends=True):
        if parte is None and linea.startswith("<<<<<<< "):
            parte, actual = "nuestro", {"nuestro": [], "base": [], "suyo": []}
        elif parte == "nuestro" and linea.startswith("||||||| "):
            parte = "base"
        elif parte in ("nuestro", "base") and linea.rstrip("\r\n") == "=======":
            parte = "suyo"
        elif parte == "suyo" and linea.startswith(">>>>>>> "):
            if any(x.strip() for x in actual["base"]):
                return None
            nuestro = actual["nuestro"]
            if nuestro and not nuestro[-1].endswith("\n"):
                nuestro[-1] += "\n"
            out += nuestro + actual["suyo"]
            parte = None
        elif parte:
            actual[parte].append(linea)
        else:
            out.append(linea)
    return None if parte else "".join(out)


def resolver_triviales(wt, patrones):
    """Intenta resolver los conflictos de una unión en curso con unir_agregados. Devuelve la lista de archivos
    resueltos, o None si algún conflicto no es trivial (entonces no toca nada)."""
    import fnmatch
    _, out = _git(wt, "diff", "--name-only", "--diff-filter=U")
    archivos = [x for x in out.splitlines() if x.strip()]
    if not archivos or not all(any(fnmatch.fnmatch(os.path.basename(f).lower(), p.lower()) or
                                   fnmatch.fnmatch(f.lower(), p.lower()) for p in patrones) for f in archivos):
        return None
    nuevos = {}
    for f in archivos:
        _git(wt, "checkout", "--conflict=diff3", "--", f)
        with open(os.path.join(wt, f), encoding="utf-8", errors="replace", newline="") as h:
            unido = unir_agregados(h.read())
        if unido is None:
            return None
        nuevos[f] = unido
    for f, texto in nuevos.items():
        with open(os.path.join(wt, f), "w", encoding="utf-8", newline="") as h:
            h.write(texto)
        _git(wt, "add", "--", f)
    return archivos


def config_publicar(cfg):
    p = dict(POR_OMISION)
    p["rama"] = (cfg.get("supervisor") or {}).get("rama_base") or cfg.get("rama_principal") or p["rama"]
    p.update(cfg.get("publicar") or {})
    return p


def _git(cwd, *args, timeout=180):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout + r.stderr).strip()


def url_remoto(repo, remoto):
    """La dirección del remoto, o "" si el proyecto no lo tiene configurado."""
    cod, out = _git(repo, "remote", "get-url", remoto, timeout=20)
    return out.strip() if cod == 0 else ""


def poner_remoto(repo, remoto, url):
    """Agrega (o cambia) el remoto del proyecto. Lo usa la interfaz cuando el usuario escribe la dirección."""
    actual = url_remoto(repo, remoto)
    cod, out = _git(repo, "remote", "set-url" if actual else "add", remoto, url, timeout=20)
    if cod:
        raise ValueError(f"no se pudo configurar el remoto: {out[-200:]}")


def lista_para_publicar(cfg, repo):
    """(sí/no, motivo): activada y con remoto."""
    p = config_publicar(cfg)
    if not p["activo"]:
        return False, "publicación desactivada (tecla g en la interfaz)"
    if not url_remoto(repo, p["remoto"]):
        return False, f"el proyecto no tiene el remoto «{p['remoto']}» configurado"
    return True, ""


def identidad(repo):
    """Argumentos de git para firmar los commits de integración si el repo no tiene user.email."""
    cod, out = _git(repo, "config", "user.email", timeout=20)
    return () if cod == 0 and out.strip() else ("-c", "user.name=flujo", "-c", "user.email=flujo@localhost")


def carpeta_worktrees(cfg, repo):
    return os.path.abspath((cfg.get("supervisor") or {}).get("worktrees") or (repo.rstrip("\\/") + "-wt"))


def verificar_union(cfg, wt, tarea):
    """Corre la batería del proyecto sobre la unión en el worktree de publicación. Devuelve (ok, resumen)."""
    nombre = f"publicar-{tarea['id']}".lower()
    env = rutas.entorno(FLUJO_DATOS=ui.DATOS, PYTHONIOENCODING="utf-8")
    subprocess.run(rutas.comando("verificar", nombre, "--repo", wt), cwd=ui.DATOS, env=env, capture_output=True,
                   stdin=subprocess.DEVNULL)
    try:
        with open(os.path.join(ui.DATOS, "estado", f"verificacion-{nombre}.json"), encoding="utf-8") as f:
            est = json.load(f)
    except (OSError, ValueError):
        return False, "la verificación de la unión no dejó resultado"
    malos = [p.get("paso", "?") for p in est.get("pasos") or [] if p.get("codigo") != 0]
    return bool(est.get("ok")), (est.get("error") or (", ".join(malos) if malos else "sin detalle"))


def publicar(cfg, repo, wt_dir, tarea, identidad=()):
    """Integra y sube la tarea aceptada. Devuelve (ok, texto). No lanza excepciones por fallos de git: los cuenta."""
    p = config_publicar(cfg)
    ok, motivo = lista_para_publicar(cfg, repo)
    if not ok:
        return False, motivo
    remoto, rama = p["remoto"], p["rama"]
    rama_tarea = tarea.get("rama") or f"tarea/{tarea['id']}"
    wt = os.path.join(wt_dir, "publicar")
    if not os.path.exists(os.path.join(wt, ".git")):
        os.makedirs(wt_dir, exist_ok=True)
        _git(repo, "worktree", "prune")
        cod, out = _git(repo, "worktree", "add", "-f", "--detach", wt, rama_tarea)
        if cod:
            return False, f"no se pudo preparar el worktree de publicación: {out[-200:]}"
    ultimo = ""
    for vuelta in (1, 2):  # si el remoto avanzó entre el fetch y el push, una vez más
        cod, out = _git(wt, "fetch", remoto, rama)
        if cod:
            return False, f"no se pudo traer {remoto}/{rama}: {out[-200:]}"
        _git(wt, "merge", "--abort")
        _git(wt, "reset", "-q", "--hard")
        _git(wt, "clean", "-qfd")
        cod, out = _git(wt, "checkout", "-q", "--detach", f"{remoto}/{rama}")
        if cod:
            return False, f"no se pudo partir de {remoto}/{rama}: {out[-200:]}"
        mensaje = (f"{tarea['id']}: {tarea['titulo']}\n\nIntegrada por el harness tras pruebas, auditoría y visto "
                   f"bueno del orquestador.")
        cod, out = _git(wt, *identidad, "merge", "--no-ff", "-m", mensaje, rama_tarea)
        if cod:
            resueltos = resolver_triviales(wt, p.get("union") or [])
            if resueltos is None:
                _git(wt, "merge", "--abort")
                return False, f"conflicto al integrar {rama_tarea} en {remoto}/{rama}: {out.splitlines()[-1][:200]}"
            cod, out = _git(wt, *identidad, "commit", "-q", "-m",
                            mensaje + f"\n\nConflictos triviales resueltos solos (los dos lados agregaron): "
                                      f"{', '.join(resueltos)}.")
            if cod:
                _git(wt, "merge", "--abort")
                return False, f"no se pudo cerrar la unión: {out[-200:]}"
        al_dia = _git(wt, "merge-base", "--is-ancestor", f"{remoto}/{rama}", rama_tarea)[0] == 0
        if p.get("verificar_integracion", True) and not al_dia and ui.verificacion(cfg).get("pruebas"):
            ok_union, resumen = verificar_union(cfg, wt, tarea)
            if not ok_union:
                _git(wt, "reset", "-q", "--hard", f"{remoto}/{rama}")
                return False, (f"la unión con lo último de {remoto}/{rama} no pasa las pruebas ({resumen[:160]}): "
                               "no se sube; hace falta una tarea que lo concilie")
        if p["incluir_registros"]:
            copiados = []
            patrones = [f"Prompts/prompts-*-{tarea['id']}.md", f"Prompts/prompts-*-{tarea['id']}-*.md",
                        f"Auditorias/auditoria-*-{tarea['id']}.md"]
            if tarea.get("ronda"):
                patrones.append(f"Auditorias/ronda-*-{tarea['ronda']}.md")
            for patron in patrones:
                for origen in glob.glob(os.path.join(repo, patron)):
                    rel = os.path.relpath(origen, repo)
                    os.makedirs(os.path.dirname(os.path.join(wt, rel)), exist_ok=True)
                    shutil.copy2(origen, os.path.join(wt, rel))
                    copiados.append(rel)
            if copiados:
                _git(wt, "add", "--", *copiados)
                _git(wt, *identidad, "commit", "-q", "-m", f"{tarea['id']}: registros (prompt y auditoría)")
        cod, out = _git(wt, "push", remoto, f"HEAD:refs/heads/{rama}")
        if cod == 0:
            _, sha = _git(wt, "rev-parse", "--short", "HEAD")
            return True, f"publicada en {remoto}/{rama} ({sha})"
        ultimo = out
        if "rejected" not in out and "fetch first" not in out and "non-fast-forward" not in out:
            break  # credenciales, rama protegida u otro: no se reintenta ni se fuerza
    return False, f"el remoto rechazó la subida: {ultimo.splitlines()[-1][:200] if ultimo else 'sin detalle'}"
