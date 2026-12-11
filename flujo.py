r"""Punto de entrada único del harness. Lo llama el flujo.cmd del proyecto.

  flujo.cmd                          interfaz: arranca, muestra y detiene a los ejecutores (app.py + supervisor.py)
  flujo.cmd demo                     la interfaz con ejecutores falsos y un repo de juguete (sin cuota)
  flujo.cmd correr                   el supervisor sin interfaz (imprime eventos; termina sin trabajo)
  flujo.cmd tarea "título" [--desc ...] [--archivos ...] [--ejecutor ...]   agrega una tarea a la cola
  flujo.cmd cola                     lista la cola
  flujo.cmd respaldar <destino.db>   copia consistente de la base (flujo.db), aunque el harness corra
  flujo.cmd tablero|dispatch [...]   tablero anterior o sus comandos (evento, ejecutor, esperar, revisar, uso, ...)
  flujo.cmd ejecutor [...]           un turno de un ejecutor de IA
  flujo.cmd verificar [...]          una batería de verificación
  flujo.cmd pruebas [...]            pruebas del propio harness
  flujo.cmd hook <Nombre>            estado en vivo de una sesión de Claude Code (lo llaman sus hooks; ver sesion.py)
  flujo.cmd empaquetar [--salida <carpeta>] [--sin-pruebas]
                                     arma el ZIP portátil (flujo-<versión>.zip) para extraer en otro proyecto
"""
import os
import runpy
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = {"tablero": "dispatch.py", "dispatch": "dispatch.py", "ejecutor": "ejecutor.py",
           "verificar": "verificar.py", "pruebas": "pruebas.py", "hook": "sesion.py", "app": "app.py"}
SUPERVISOR = ("correr", "tarea", "entrada", "asignar", "reactivar", "auditoria", "veredicto", "cola", "respaldar",
              "ejecutor-agregar", "ejecutor-quitar", "cli-agregar")
# Lo que lleva el ZIP (además del flujo.cmd portátil y la marca .portatil, que se generan).
CONTENIDO = ("flujo.py", "ejecutor.py", "dispatch.py", "verificar.py", "ui.py", "pruebas.py", "sesion.py", "estilo.py", "falso_cli.py", "db.py",
             "supervisor.py", "app.py", "recarga.py", "auditoria.py", "limite_lecturas.py",
             "INSTALAR.md", "flujo-autonomo.md",
             # Hooks del orquestador (aviso de fin y ciclo sin pausas) y reglas de comandos para el ejecutor Claude.
             "avisar_fin.py", "no_parar.py", "reglas_claude.md",
             # Skill «caveman» como plugin de AGY (agy plugin install <flujo>\plugins\caveman).
             "plugins/caveman/plugin.json", "plugins/caveman/skills/caveman/SKILL.md")


def empaquetar(args):
    sys.path.insert(0, HERE)
    import ui
    salida = os.path.join(HERE, "dist")
    if "--salida" in args:
        salida = os.path.abspath(args[args.index("--salida") + 1])
    if "--sin-pruebas" not in args:
        print("Corriendo las pruebas antes de empaquetar...", flush=True)
        r = subprocess.run([sys.executable, os.path.join(HERE, "pruebas.py")])
        if r.returncode != 0:
            sys.exit("Hay pruebas en rojo: no se arma el ZIP.")
    faltan = [f for f in CONTENIDO if not os.path.exists(os.path.join(HERE, f))]
    if faltan:
        sys.exit(f"Faltan archivos para el ZIP: {', '.join(faltan)}")
    os.makedirs(salida, exist_ok=True)
    zip_path = os.path.join(salida, f"flujo-{ui.VERSION}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in CONTENIDO:
            z.write(os.path.join(HERE, f), f"flujo/{f}")
        z.writestr("flujo/flujo.cmd", ui.LANZADOR_PORTATIL.replace("\n", "\r\n"))
        z.writestr("flujo/.portatil", f"flujo {ui.VERSION}\n")
    print(f"ZIP listo: {zip_path} ({os.path.getsize(zip_path) // 1024} KB, versión {ui.VERSION})")
    print("Se extrae dentro de la carpeta del proyecto (queda <proyecto>\\flujo\\) y se abre con flujo\\flujo.cmd.")


def preparar_demo(d=None):
    """Carpeta temporal con un repo de juguete, tres ejecutores falsos y tareas de ejemplo (una falla las pruebas
    y otra el ejecutor, para ver reintentos y «Para ti»). Devuelve la carpeta de datos."""
    import json
    import tempfile
    d = d or tempfile.mkdtemp(prefix="flujo-demo-")
    os.makedirs(d, exist_ok=True)
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src"))
    archivos = {"README.md": "# Proyecto de demostración\n", "src/caja.py": "def total(xs):\n    return sum(xs)\n",
                "src/ticket.py": "def linea(p, c):\n    return f'{p} x{c}'\n",
                "check.py": ("import os, sys\nfor r, ds, fs in os.walk('.'):\n    ds[:] = [x for x in ds if x != '.git']\n"
                             "    for f in fs:\n        if open(os.path.join(r, f), errors='replace').read().startswith('ROTO'):\n"
                             "            print('FAILED', f); sys.exit(1)\nprint('12 passed')\n")}
    for nombre, texto in archivos.items():
        with open(os.path.join(repo, nombre), "w", encoding="utf-8") as f:
            f.write(texto)
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.name=demo", "-c", "user.email=demo@localhost", "commit", "-qm", "inicio"]):
        subprocess.run(["git", "-C", repo] + args, check=True, capture_output=True)
    cfg = {"proyecto": "Demostración", "subtitulo": "ejecutores falsos", "repo": repo, "cli_por_omision": "falso",
           "ejecutores": {"falso": {"nombre": "Falso"}},
           "verificacion": {"pruebas": [sys.executable, "check.py"], "compilar": [], "variantes": [], "interfaz": [],
                            "candado": "", "ocupado": [], "path_extra": []},
           "supervisor": {"ejecutores": [{"nombre": "Falso A", "cli": "falso"}, {"nombre": "Falso B", "cli": "falso"},
                                         {"nombre": "Falso C", "cli": "falso"}],
                          "max_intentos": 3, "worktrees": os.path.join(d, "wt"), "detener_si_vacio": True},
           "estilo_ejecutores": "",
           # La demo falla a propósito (reintentos y «Para ti»); la pausa por racha la cortaría a la mitad.
           "limites": {"intentos_sin_avance": 0}}
    with open(os.path.join(d, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.environ["FLUJO_DATOS"] = d
    sys.path.insert(0, HERE)
    import db
    base = db.abrir(d)
    for titulo, desc, arch in [
        ("Redondeo del total", "FALSO: segundos 16", ["src/caja.py"]),
        ("Formato de la línea del ticket", "FALSO: segundos 12", ["src/ticket.py"]),
        ("Documentar la caja", "FALSO: segundos 10", ["README.md"]),
        ("Impuestos en el total", "FALSO: segundos 14", ["src/caja.py"]),
        ("Cambio que rompe las pruebas", "FALSO: segundos 8\nFALSO: rompe src/roto.py", ["src/roto.py"]),
        ("CLI que falla y no informa consumo", "FALSO: segundos 6\nFALSO: falla\nFALSO: sin-uso", ["docs/"]),
    ]:
        base.agregar(titulo, desc, arch)
    base.cerrar()
    return d


REINICIAR = 75  # lo mismo que recarga.REINICIAR (aquí sin importarlo: flujo.py no se recarga a sí mismo)


def con_recarga(script, args):
    """Corre la interfaz o «correr» en otro proceso y lo vuelve a lanzar cuando sale pidiendo reinicio porque cambió
    el código del harness (recarga.py). Los ejecutores no se enteran: son otros procesos y el supervisor nuevo los
    retoma. flujo.py mismo no se recarga: sus cambios rigen la próxima vez que se abra el harness."""
    while True:
        try:
            r = subprocess.run([sys.executable, os.path.join(HERE, script)] + args)
        except KeyboardInterrupt:
            return 130
        if r.returncode != REINICIAR:
            return r.returncode
        print("Harness actualizado: se reinicia con el código nuevo…", flush=True)


def main():
    # Con la salida redirigida (pipe, archivo), Windows usa cp1252 y los símbolos del tablero (▌ ✔) la romperían.
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = sys.argv[1:]
    nombre = args[0].lower() if args else "app"
    if nombre in ("-h", "--help", "ayuda"):
        print(__doc__)
        return
    if nombre == "empaquetar":
        empaquetar(args[1:])
        return
    if nombre == "demo":
        print("Demostración en", preparar_demo())
        nombre, args = "app", ["app"]
    if not args:
        nombre, args = "app", ["app"]
    if nombre == "app":
        sys.exit(con_recarga("app.py", args[1:]))
    if nombre == "correr":
        sys.exit(con_recarga("supervisor.py", args))
    if nombre in SUPERVISOR:
        sys.path.insert(0, HERE)
        import supervisor
        sys.exit(supervisor.main(args))
    if nombre not in SCRIPTS:
        sys.exit(f"«{nombre}» no es un comando del harness. Usa: {', '.join(sorted(set(SCRIPTS)))} o empaquetar.")
    script = os.path.join(HERE, SCRIPTS[nombre])
    sys.argv = [script] + args[1:]
    sys.path.insert(0, HERE)
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
