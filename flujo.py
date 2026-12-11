r"""Punto de entrada único del harness. Lo llama el flujo.cmd del proyecto.

  flujo.cmd                          tablero
  flujo.cmd tablero|dispatch [...]   tablero o sus comandos (evento, ejecutor, esperar, revisar, uso, ...)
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
           "verificar": "verificar.py", "pruebas": "pruebas.py", "hook": "sesion.py"}
# Lo que lleva el ZIP (además del flujo.cmd portátil y la marca .portatil, que se generan).
CONTENIDO = ("flujo.py", "ejecutor.py", "dispatch.py", "verificar.py", "ui.py", "pruebas.py", "sesion.py", "estilo.py", "falso_cli.py",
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


def main():
    # Con la salida redirigida (pipe, archivo), Windows usa cp1252 y los símbolos del tablero (▌ ✔) la romperían.
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = sys.argv[1:]
    nombre = args[0].lower() if args else "tablero"
    if nombre in ("-h", "--help", "ayuda"):
        print(__doc__)
        return
    if nombre == "empaquetar":
        empaquetar(args[1:])
        return
    if nombre not in SCRIPTS:
        sys.exit(f"«{nombre}» no es un comando del harness. Usa: {', '.join(sorted(set(SCRIPTS)))} o empaquetar.")
    script = os.path.join(HERE, SCRIPTS[nombre])
    sys.argv = [script] + args[1:]
    sys.path.insert(0, HERE)
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
