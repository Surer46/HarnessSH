"""Publicar en el remoto (GitHub u otro) lo que ya pasó las pruebas, tiene su auditoría y el orquestador aceptó.

Solo si el proyecto lo activó («publicar» en config.json, desde la interfaz con la tecla g) y tiene ese remoto en git.
Nunca toca la carpeta de trabajo del usuario: integra en un worktree propio (<worktrees>/publicar):
  1. trae lo último del remoto (git fetch);
  2. parte de <remoto>/<rama> y une la rama de la tarea (merge --no-ff, con mensaje que nombra la tarea);
  3. agrega los registros de la tarea (su prompt y su auditoría) en un commit aparte, si «incluir_registros»;
  4. sube (git push <remoto> HEAD:<rama>). Si el remoto avanzó mientras tanto, lo intenta una vez más.
Un conflicto o un rechazo (credenciales, rama protegida) no se fuerza nunca: se aborta y la tarea pasa a «Para ti».
Las credenciales son las que el usuario ya tenga en git; el harness no las pide ni las guarda.

config.json -> "publicar": {"activo": false, "remoto": "origin", "rama": "main", "incluir_registros": true}
"""
import glob
import os
import shutil
import subprocess

POR_OMISION = {"activo": False, "remoto": "origin", "rama": "main", "incluir_registros": True}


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
        cod, out = _git(wt, *identidad, "merge", "--no-ff", "-m",
                        f"{tarea['id']}: {tarea['titulo']}\n\nIntegrada por el harness tras pruebas, auditoría y "
                        f"visto bueno del orquestador.", rama_tarea)
        if cod:
            _git(wt, "merge", "--abort")
            return False, f"conflicto al integrar {rama_tarea} en {remoto}/{rama}: {out.splitlines()[-1][:200]}"
        if p["incluir_registros"]:
            copiados = []
            for patron in (f"Prompts/prompts-*-{tarea['id']}.md", f"Prompts/prompts-*-{tarea['id']}-*.md",
                           f"Auditorias/auditoria-*-{tarea['id']}.md"):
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
