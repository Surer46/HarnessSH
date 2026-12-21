r"""CLI de IA falsa para probar el harness sin gastar cuota (adaptador «falso» de ejecutor.py).

Recibe el prompt por la entrada estándar y simula un turno: lee archivos del repo, lanza un subagente y un comando en
segundo plano, edita de verdad un archivo y termina con un resultado. Imprime un evento JSON por renglón.

Instrucciones dentro del prompt (un renglón cada una, opcionales):
  FALSO: falla            termina con error (código 3)
  FALSO: sin-uso          no informa tokens (el harness debe anotarlo como «no reportado»)
  FALSO: edita <ruta>     agrega un renglón a ese archivo (por omisión, falso/<tarea>.md)
  FALSO: rompe <ruta>     escribe «ROTO» en ese archivo (para que fallen las pruebas del proyecto)
  FALSO: sin-cuota [nombre]   a mitad del turno se queda «sin cuota» (429), solo si es ese ejecutor
                          (FLUJO_EJECUTOR, lo pone el supervisor); sin nombre, cualquiera
  FALSO: cuota-vuelve <min>   con sin-cuota, el mensaje dice cuándo vuelve («try again in <min> minutes»)
  FALSO: sesion-vencida [nombre]   falla al instante como una CLI sin sesión, solo si es ese ejecutor
  FALSO: duda <texto>     deja esa DUDA en su entrega
  FALSO: no-edita [nombre]   termina bien sin cambiar nada, solo si es ese ejecutor
  FALSO: segundos <n>     duración aproximada del turno (por omisión 6)
  FALSO: no-arranca       falla al instante, sin consumo ni cambios (como un modelo que ya no existe)
  FALSO: imagenes <n>     lee n imágenes (para probar la muestra máxima)
  FALSO: leccion <texto>  propone esa lección en su entrega
  FALSO: abre-otro        escribe un guion que lanza otro programa (para las alertas)
  FALSO: borra <ruta>     borra ese archivo, además de editar
  FALSO: cuelga <n> [nombre]   lanza n comandos que no terminan, uno tras otro (para el guardián)
  FALSO: lento <n> [nombre]   tras la primera edición espera n segundos de verdad (aunque FLUJO_FALSO_VEL sea 0);
                          con nombre, solo ese ejecutor
  TAREA: <id>             nombre de la tarea (lo pone el supervisor)
Variable FLUJO_FALSO_VEL: multiplica las esperas (0 = sin esperas, para las pruebas).
"""
import json
import os
import re
import subprocess
import sys
import time
import uuid


def e(**x):
    print(json.dumps(x, ensure_ascii=False), flush=True)


def main():
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    prompt = sys.stdin.read()
    ins = {m.group(1).lower(): m.group(2).strip() for m in re.finditer(r"^FALSO:[ \t]*(\S+)[ \t]*(.*)$", prompt, re.M)}
    tarea = (re.search(r"^TAREA:\s*(\S+)", prompt, re.M) or [None, "x"])[1]
    vel = float(os.environ.get("FLUJO_FALSO_VEL", "1"))
    total = float(ins.get("segundos") or 6)
    pausa = lambda f: time.sleep(max(0.0, total * f * vel))  # noqa: E731
    t0 = time.time()
    conv = "falso-" + uuid.uuid4().hex[:8]
    e(tipo="init", conv=conv, modelo="falso-1")
    if "no-arranca" in ins:
        e(tipo="fin", status="ERROR", respuesta="Error: model not found", uso={}, duracion=0.1, conv=conv)
        sys.exit(3)

    vencida = ins.get("sesion-vencida")
    if "sesion-vencida" in ins and (not vencida or vencida.lower() == os.environ.get("FLUJO_EJECUTOR", "").lower()):
        e(tipo="fin", status="ERROR", respuesta="Failed to authenticate: this login reached its time limit", uso={},
          duracion=0.1, conv=conv)
        sys.exit(1)

    archivos = sorted(f for f in os.listdir(".") if os.path.isfile(f) and not f.startswith("."))[:3]
    for i, f in enumerate(archivos):
        e(tipo="tool", id=f"r{i}", nombre="Read", params={"file_path": os.path.abspath(f)})
        pausa(0.03)
        e(tipo="tool_fin", id=f"r{i}")
    for i in range(int(ins.get("imagenes") or 0)):
        e(tipo="tool", id=f"img{i}", nombre="Read", params={"file_path": os.path.abspath(f"capturas/c{i}.png")})
        e(tipo="tool_fin", id=f"img{i}")
        pausa(0.01)
    if "sin-uso" not in ins:
        e(tipo="uso", uso={"input": 600, "output": 100})  # consumo parcial, como Claude y OpenCode
    e(tipo="texto", texto=f"Reviso la tarea {tarea} y preparo el cambio.")
    pausa(0.08)

    # Subagente en segundo plano con dos acciones propias, y un comando en segundo plano.
    e(tipo="tool", id="sub1", nombre="Agent", params={"description": f"Explora el contexto de {tarea}"})
    e(tipo="tool", id="bg1", nombre="Bash", params={"command": "pruebas --observar", "run_in_background": True})
    e(tipo="tool_fin", id="bg1")
    for i, f in enumerate(archivos[:2] or ["README.md"]):
        e(tipo="tool", id=f"s{i}", nombre="Grep", params={"pattern": "TODO", "path": f}, padre="sub1")
        pausa(0.1)
        e(tipo="tool_fin", id=f"s{i}", padre="sub1")
    e(tipo="tool_fin", id="sub1")

    destino = ins.get("edita") or os.path.join("falso", f"{tarea}.md")
    roto = ins.get("rompe")
    if "abre-otro" in ins:
        e(tipo="tool", id="x1", nombre="Write", params={"file_path": os.path.abspath("rodeo.gd"),
                                                        "content": 'OS.execute("python", ["tools/x.py"], [])'})
        e(tipo="tool_fin", id="x1")
    if ins.get("borra"):
        os.remove(ins["borra"])
    quieto = "no-edita" in ins and (ins["no-edita"] or os.environ.get("FLUJO_EJECUTOR", "")).lower() \
        == os.environ.get("FLUJO_EJECUTOR", "").lower()
    for i, ruta in enumerate([] if quieto else [destino] + ([roto] if roto else [])):
        e(tipo="tool", id=f"w{i}", nombre="Edit", params={"file_path": os.path.abspath(ruta)})
        os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
        with open(ruta, "a" if ruta == destino else "w", encoding="utf-8") as f:
            f.write(f"- {tarea}: cambio del ejecutor falso\n" if ruta == destino else "ROTO\n")
        pausa(0.05)
        e(tipo="tool_fin", id=f"w{i}")
        lento = (ins.get("lento") or "").split(None, 1)
        if i == 0 and lento and (len(lento) == 1 or lento[1].lower() == os.environ.get("FLUJO_EJECUTOR", "").lower()):
            e(tipo="tool", id="lento", nombre="Bash", params={"command": "proceso largo"})
            time.sleep(float(lento[0]))
            e(tipo="tool_fin", id="lento")
        cuelga = (ins.get("cuelga") or "").split(None, 1)
        if i == 0 and cuelga and (len(cuelga) == 1 or cuelga[1].lower() == os.environ.get("FLUJO_EJECUTOR", "").lower()):
            for k in range(int(cuelga[0])):
                e(tipo="tool", id=f"g{k}", nombre="Bash", params={"command": f"C:/Godot/godot.exe --headless --script s{k}.gd"})
                time.sleep(1)
                subprocess.run([sys.executable, "-c", "import time; time.sleep(120)"])
                e(tipo="tool_fin", id=f"g{k}")
        cuota = ins.get("sin-cuota")
        if "sin-cuota" in ins and (not cuota or cuota.lower() == os.environ.get("FLUJO_EJECUTOR", "").lower()):
            e(tipo="texto", texto="Error: Quota exceeded for this model (429 RESOURCE_EXHAUSTED).")
            vuelve = ins.get("cuota-vuelve")
            e(tipo="fin", status="CUOTA", uso={}, duracion=round(time.time() - t0, 2),
              respuesta="Quota exceeded (429)" + (f". Please try again in {vuelve} minutes." if vuelve else ""),
              conv=conv)
            sys.exit(4)

    e(tipo="tool", id="c1", nombre="Bash", params={"command": "pruebas del proyecto"})
    pausa(0.2)
    e(tipo="tool_fin", id="c1")
    leccion = ins.get("leccion") or "ninguna"
    e(tipo="texto", texto=f"Listo.\nDECISIÓN: cambio mínimo en un archivo.\nDUDA: {ins.get('duda') or 'ninguna.'}\nPENDIENTE: nada.\n"
                          f"LECCIÓN: {leccion}")
    pausa(0.1)

    falla = "falla" in ins
    uso = {} if "sin-uso" in ins else {"input_tokens": 1200, "output_tokens": 340, "thinking_tokens": 90,
                                       "cache_read_tokens": 800, "total_tokens": 1540}
    e(tipo="fin", status="ERROR" if falla else "SUCCESS", respuesta="falló a propósito" if falla else "Listo.",
      uso=uso, duracion=round(time.time() - t0, 2), conv=conv)
    sys.exit(3 if falla else 0)


if __name__ == "__main__":
    main()
