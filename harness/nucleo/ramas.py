"""Limpiar las ramas de tareas que ya no hacen falta: «flujo.cmd ramas» las cuenta y «flujo.cmd ramas --limpiar» las borra.

Solo se borra una rama «tarea/<id>» que creó el harness, y solo si su trabajo ya está a salvo:
- la tarea está aceptada y su rama entera está dentro de lo publicado (o de la rama base, sin publicación);
- con --descartadas, también las de tareas descartadas (su trabajo no se usó; se pierde de verdad).
Nunca una rama de una tarea abierta, ni una que tenga un worktree con cambios sin guardar. Si la tiene un worktree limpio del
harness, ese worktree la suelta antes. Con «publicar.limpiar_ramas», la rama se borra sola al terminar de publicarse.
"""
import os
import subprocess

from harness.nucleo import publicar


def _git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout + r.stderr).strip()


def destino(cfg, repo):
    """Contra qué se comprueba que el trabajo está a salvo: lo publicado, o la rama base si no se publica."""
    p = publicar.config_publicar(cfg)
    if p["activo"]:
        return f"{p['remoto']}/{p['rama']}"
    return (cfg.get("supervisor") or {}).get("rama_base") or cfg.get("rama_principal") or "main"


def _worktrees(repo):
    """{rama: carpeta} de las ramas abiertas en algún worktree."""
    out, actual = {}, None
    for linea in _git(repo, "worktree", "list", "--porcelain")[1].splitlines():
        if linea.startswith("worktree "):
            actual = linea[len("worktree "):].strip()
        elif linea.startswith("branch refs/heads/") and actual:
            out[linea[len("branch refs/heads/"):]] = actual
    return out


def revisar(base, cfg, repo, descartadas=False):
    """{"borrar": [(rama, motivo)], "quedan": [(rama, por qué)]} sin tocar nada."""
    a_salvo, abiertas = destino(cfg, repo), _worktrees(repo)
    wt_harness = os.path.normcase(publicar.carpeta_worktrees(cfg, repo))
    borrar, quedan = [], []
    for rama in _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/tarea/")[1].splitlines():
        t = base.tarea(rama.split("/", 1)[1])
        if not t:
            quedan.append((rama, "no es de ninguna tarea de esta cola"))
            continue
        if t["estado"] == "aceptada":
            if _git(repo, "merge-base", "--is-ancestor", rama, a_salvo)[0]:
                quedan.append((rama, f"aceptada, pero no está entera en {a_salvo}"))
                continue
            motivo = f"aceptada y dentro de {a_salvo}"
        elif t["estado"] == "cancelada" and descartadas:
            motivo = "descartada"
        else:
            quedan.append((rama, "descartada (se borra con --descartadas)" if t["estado"] == "cancelada"
                           else f"la tarea está {t['estado'].replace('_', ' ')}"))
            continue
        wt = abiertas.get(rama)
        if wt and not os.path.normcase(os.path.abspath(wt)).startswith(wt_harness):
            quedan.append((rama, f"abierta en {wt}, que no es del harness"))
        elif wt and _git(wt, "status", "--porcelain")[1]:
            quedan.append((rama, f"abierta en {wt} con cambios sin guardar"))
        else:
            borrar.append((rama, motivo))
    return {"borrar": borrar, "quedan": quedan}


def borrar(repo, rama):
    """Borra una rama ya revisada; si un worktree limpio del harness la tiene, la suelta antes. (ok, texto)."""
    wt = _worktrees(repo).get(rama)
    if wt:
        cod, out = _git(wt, "checkout", "-q", "--detach")
        if cod:
            return False, f"{rama}: no se pudo soltar de {wt} ({out[-150:]})"
    cod, out = _git(repo, "branch", "-D", rama)
    return cod == 0, rama if cod == 0 else f"{rama}: {out[-150:]}"


def limpiar(base, cfg, repo, hacer=False, descartadas=False):
    """El texto de «flujo.cmd ramas»."""
    r = revisar(base, cfg, repo, descartadas)
    out = [f"{len(r['borrar'])} rama(s) se pueden borrar · {len(r['quedan'])} se quedan"]
    if hacer:
        hechas, fallos = [], []
        for rama, _ in r["borrar"]:
            ok, texto = borrar(repo, rama)
            (hechas if ok else fallos).append(texto)
        out = [f"Borradas {len(hechas)} rama(s)" + (f"; {len(fallos)} no se pudieron:" if fallos else "")] + [f"  {x}" for x in fallos]
        if hechas:
            base.evento("ramas", f"Ramas de tareas borradas: {len(hechas)} ({', '.join(hechas[:10])}"
                                 + (f" y {len(hechas) - 10} más" if len(hechas) > 10 else "") + ")")
    else:
        out += [f"  borrar  {rama}  ·  {m}" for rama, m in r["borrar"]]
        if r["borrar"]:
            out.append("«flujo.cmd ramas --limpiar» las borra")
    out += [f"  queda   {rama}  ·  {m}" for rama, m in r["quedan"]]
    return "\n".join(out)


def tras_publicar(base, cfg, repo, tid):
    """Con «publicar.limpiar_ramas», la rama de una tarea recién publicada se borra si quedó entera en lo publicado."""
    if not publicar.config_publicar(cfg).get("limpiar_ramas"):
        return ""
    rama = (base.tarea(tid) or {}).get("rama") or f"tarea/{tid}"
    if not any(x == rama for x, _ in revisar(base, cfg, repo)["borrar"]):
        return ""
    ok, texto = borrar(repo, rama)
    return f" · rama {rama} borrada" if ok else f" · no se pudo borrar la rama: {texto}"
