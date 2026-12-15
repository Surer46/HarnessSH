"""La autonomía del orquestador: que lo llamen solo cuando hay algo suyo, y entonces lo haga sin preguntar.

Lo suyo es una auditoría por revisar o una tarea que terminó bloqueada. Nada más: con la cola vacía o mientras el
supervisor trabaja, no se le llama (2026-12-14: antes se le llamaba en cada turno). En la 1.4.2 lo hacían no_parar.py
y avisar_fin.py; esto es lo mismo, mirando la base del supervisor:

  flujo.cmd hook-orquestador          hook Stop: si al terminar su turno queda algo suyo, no lo deja terminar y le dice
                                      qué hacer, sin preguntar al usuario. Si no, lo deja ir.
  flujo.cmd hook-orquestador --despertar
                                      hook PostToolUse en segundo plano (asyncRewake, sin gastar tokens): si hay trabajo
                                      en curso, espera; cuando una tarea queda por revisar o bloqueada, despierta a la
                                      sesión con el aviso. Uno a la vez; sin trabajo en curso, termina enseguida.
  flujo.cmd esperar [--max-min 360]   lo mismo a mano (en segundo plano), para una sesión sin los hooks.
  flujo.cmd orquestador --instalar --carpeta <dir>
                                      deja los dos hooks en <dir>/.claude/settings.local.json (sin tocar lo demás) y lo
                                      saca de git (.git/info/exclude, solo local).

Nunca lo retiene: con pausa, en el horario de cierre (solo en el principal) o en la segunda vuelta del hook
(stop_hook_active: lo que falta es del usuario y ya lo dijo).
"""
import argparse
import json
import os
import sys
import time

from harness.comun import rutas, ui
from harness.nucleo import db as dbmod

LATIDO_VIEJO = 30      # segundos sin latido del supervisor: no está corriendo
ESPERA = "esperando.json"  # lo escribe «flujo.cmd esperar» mientras espera (pid y latido)


def _base():
    path = os.path.join(ui.DATOS, "flujo.db")
    return dbmod.abrir(ui.DATOS) if os.path.exists(path) else None


def alguien_espera():
    try:
        with open(os.path.join(ui.DATOS, "estado", ESPERA), encoding="utf-8") as f:
            d = json.load(f)
        return time.time() - float(d.get("latido", 0)) < LATIDO_VIEJO
    except (OSError, ValueError):
        return False


def para_el_orquestador(base, marcar=True):
    """Lo que le toca al orquestador ahora, en renglones cortos (vacío si nada). Una tarea bloqueada se le avisa una
    vez por cada cambio (con marcar): si su decisión es del usuario, no lo retiene turno tras turno."""
    out = []
    revisar = base.tareas("por_revisar")
    if revisar:
        out.append(f"{len(revisar)} por revisar ({', '.join(t['id'] for t in revisar)}): lee cada auditoría y su diff "
                   "y da tu veredicto con «flujo.cmd veredicto <tarea> acepta|corrige|descarta \"motivo\"»")
    bloqueadas = [t for t in base.tareas("bloqueada", "fallida") if not base.meta(f"visto_bloqueo:{t['id']}")
                  == repr(t.get("actualizada"))]
    if bloqueadas and marcar:
        for t in bloqueadas:
            base.poner_meta(f"visto_bloqueo:{t['id']}", repr(t.get("actualizada")))
    if bloqueadas:
        out.append(f"{len(bloqueadas)} bloqueada(s) ({', '.join(t['id'] for t in bloqueadas)}): lee su auditoría y "
                   "decide. Si el error fue tuyo (prompt, dependencia, configuración), «flujo.cmd reintentar <tarea> "
                   "\"motivo\" [--prompt <archivo>] [--desde-cero]»; si no, reasigna o descarta. Solo si de verdad la "
                   "decisión es del usuario, déjalo en «Para ti»")
    return out


def _terminadas(base):
    """Las tareas que ya le tocan al orquestador (por revisar o bloqueadas): para despertarlo solo con las nuevas."""
    return {t["id"]: repr(t.get("actualizada")) for t in base.tareas("por_revisar", "bloqueada", "fallida")}


def hook_stop():
    """Hook Stop: imprime {"decision": "block", "reason": ...} si el orquestador no debe terminar todavía."""
    try:
        datos = json.load(sys.stdin)
    except (ValueError, OSError):
        datos = {}
    if datos.get("stop_hook_active"):
        return 0  # segunda vuelta: lo que queda es del usuario y ya lo dijo
    cfg = ui.load_config()
    if os.path.exists(ui.PAUSA) or (ui.en_cierre(cfg) and not ui.extension_activa()):
        return 0
    base = _base()
    if base is None:
        return 0
    try:
        tareas = para_el_orquestador(base)
        if not tareas:
            return 0  # nada suyo: termina su turno (el despertador lo llamará cuando lo haya)
        razon = ("Hay trabajo tuyo y el flujo es autónomo: hazlo ahora, sin preguntar al usuario si quiere que lo "
                 "hagas (flujo-autonomo.md). " + " · ".join(tareas) + ". Solo para lo de «Para ti» (instalar, "
                 "permisos, producto, subir sin publicación activa) se pregunta al usuario.")
    finally:
        base.cerrar()
    print(json.dumps({"decision": "block", "reason": razon}, ensure_ascii=False))
    return 0


def esperar(max_min):
    """Bloquea hasta que haya algo para el orquestador (o pausa) y lo resume; código 0. 2 si se venció el plazo."""
    path = os.path.join(ui.DATOS, "estado", ESPERA)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    inicio = time.time()
    try:
        while True:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "latido": time.time(), "desde": inicio}, f)
            base = _base()
            if base is not None:
                try:
                    tareas = para_el_orquestador(base)
                finally:
                    base.cerrar()
                if tareas:
                    print("[flujo] Hay trabajo para el orquestador (hazlo sin preguntar; flujo-autonomo.md):")
                    for t in tareas:
                        print(f"  - {t}")
                    return 0
            if os.path.exists(ui.PAUSA):
                print(f"[flujo] El flujo está en pausa: {ui.motivo_pausa()}")
                return 0
            if max_min and time.time() - inicio > max_min * 60:
                print(f"[flujo] Sin novedad tras {max_min:g} min; el supervisor sigue trabajando. Vuelve a esperar.")
                return 2
            time.sleep(5)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def despertar(limite_s=6 * 3600):
    """Hook asíncrono (asyncRewake): con trabajo en curso, espera sin gastar tokens y, cuando una tarea queda por
    revisar o bloqueada, despierta a la sesión con el aviso (código 2). Sin trabajo en curso, o si ya hay otro
    esperando, termina enseguida (código 0) y no la despierta."""
    try:
        json.load(sys.stdin)
    except (ValueError, OSError):
        pass
    if alguien_espera():
        return 0
    base = _base()
    if base is None:
        return 0
    try:
        if not base.tareas("pendiente", "corriendo", "verificando"):
            return 0
        antes = _terminadas(base)
    finally:
        base.cerrar()
    path = os.path.join(ui.DATOS, "estado", ESPERA)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    inicio = time.time()
    try:
        while time.time() - inicio < limite_s:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "latido": time.time(), "desde": inicio}, f)
            if os.path.exists(ui.PAUSA):
                return 0
            base = _base()
            try:
                nuevas = {k: v for k, v in _terminadas(base).items() if antes.get(k) != v}
                if nuevas:
                    tareas = para_el_orquestador(base)
                    print("[flujo] Terminó trabajo en cola: " + (" · ".join(tareas) or ", ".join(nuevas))
                          + ". Hazlo sin preguntar al usuario (flujo-autonomo.md).", file=sys.stderr)
                    return 2
                if not base.tareas("pendiente", "corriendo", "verificando"):
                    return 0  # terminó sin nada para el orquestador (p. ej. lo aceptó el mecánico)
            finally:
                base.cerrar()
            time.sleep(5)
        return 0
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def comando_hook(datos, *extra):
    return (f'python "{rutas.archivo("flujo.py").replace(os.sep, "/")}" hook-orquestador '
            f'--datos "{datos.replace(os.sep, "/")}"' + "".join(f" {x}" for x in extra))


def instalar(carpeta):
    """Deja los hooks del orquestador (Stop y el despertador PostToolUse asíncrono) en
    <carpeta>/.claude/settings.local.json sin tocar lo demás (reinstalar no duplica) y lo saca de git si <carpeta> es
    la raíz de un repo. Devuelve un texto."""
    carpeta = os.path.abspath(carpeta)
    path = os.path.join(carpeta, ".claude", "settings.local.json")
    ajustes = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            ajustes = json.load(f)
    hooks = ajustes.setdefault("hooks", {})
    for evento in ("Stop", "PostToolUse"):  # quita una instalación anterior antes de poner la de ahora
        grupos = hooks.setdefault(evento, [])
        for g in grupos:
            g["hooks"] = [h for h in g.get("hooks", []) if "hook-orquestador" not in h.get("command", "")]
        grupos[:] = [g for g in grupos if g.get("hooks")]
    hooks["Stop"].append({"hooks": [{"type": "command", "command": comando_hook(ui.DATOS), "timeout": 30}]})
    hooks["PostToolUse"].append({"matcher": "*", "hooks": [{"type": "command", "asyncRewake": True, "timeout": 21600,
                                                             "command": comando_hook(ui.DATOS, "--despertar")}]})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ajustes, f, ensure_ascii=False, indent=2)
    excluido = ""
    exclude = os.path.join(carpeta, ".git", "info", "exclude")
    if os.path.isdir(os.path.join(carpeta, ".git")):
        actual = open(exclude, encoding="utf-8").read() if os.path.exists(exclude) else ""
        if "/.claude/settings.local.json" not in actual.split():
            os.makedirs(os.path.dirname(exclude), exist_ok=True)
            with open(exclude, "a", encoding="utf-8") as f:
                f.write(("" if actual.endswith("\n") or not actual else "\n") + "/.claude/settings.local.json\n")
            excluido = " y quedó fuera de git (.git/info/exclude)"
    cfg_path = os.path.join(ui.DATOS, "config.json")
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["orquestador"] = {"carpeta": carpeta}
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return f"Hook del orquestador en {path}{excluido}. Rige desde el próximo turno de esa sesión."


def instalado(carpeta):
    try:
        with open(os.path.join(carpeta, ".claude", "settings.local.json"), encoding="utf-8") as f:
            ajustes = json.load(f)
    except (OSError, ValueError):
        return False
    hooks = ajustes.get("hooks") or {}
    tiene = lambda ev, marca: any(marca(h.get("command", "")) for g in hooks.get(ev, [])  # noqa: E731
                                  for h in g.get("hooks", []))
    return (tiene("Stop", lambda c: "hook-orquestador" in c and "--despertar" not in c)
            and tiene("PostToolUse", lambda c: "hook-orquestador" in c and "--despertar" in c))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "hook-orquestador":
        return despertar() if "--despertar" in argv else hook_stop()
    ap = argparse.ArgumentParser(prog="flujo.cmd")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("esperar", help="espera a que haya trabajo para el orquestador (en segundo plano)")
    e.add_argument("--max-min", type=float, default=360)
    o = sub.add_parser("orquestador", help="instala el hook que mantiene autónomo al orquestador")
    o.add_argument("--instalar", action="store_true", required=True)
    o.add_argument("--carpeta", required=True, help="carpeta donde corre la sesión del orquestador")
    a = ap.parse_args(argv)
    if a.cmd == "esperar":
        return esperar(a.max_min)
    print(instalar(a.carpeta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
