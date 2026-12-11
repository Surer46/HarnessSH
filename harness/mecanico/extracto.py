"""Extracto de una salida larga para dársela a un modelo: la causa raíz primero, nunca solo el final.

En compiladores y pruebas (CMake, C/C++, pytest, Godot, cargo, dotnet, Jest...) el final suele ser un resumen genérico
(«12 failed») o errores en cascada, y la causa quedó arriba. El extracto junta, en este orden:
  1. el primer bloque de error, con unas líneas de contexto;
  2. los renglones que la herramienta marca como error o fallo (sin repetir los del bloque);
  3. el final (el resumen).
Una herramienta sin reconocedor igual recibe el primer bloque de error más el final.
"""
import re

# Renglones que marcan un error o un fallo, de las herramientas más comunes.
MARCAS = re.compile("|".join((
    r"\berror\b\s*[:(\[]", r"\bfatal error\b", r"CMake Error", r"undefined reference",   # C/C++, CMake, enlazador
    r"^E\s{2,}\S", r"^FAILED\s", r"^ERROR\s", r"Traceback \(most recent call last\)",     # pytest, Python
    r"SCRIPT ERROR", r"^\s*ERROR:", r"Parse Error", r"\[FAIL",                            # Godot, GUT
    r"^error\[E\d+\]", r"panicked at",                                                    # cargo
    r"error CS\d+", r"^\s*Failed\s+\S",                                                   # dotnet
    r"●\s", r"✕", r"FAIL\s+\S",                                                           # Jest / Vitest
    r"^--- FAIL",                                                                          # go test
)), re.I | re.M)

# Líneas de resumen (las mismas que reconoce verificar.py), para que el final siempre traiga la cuenta.
RESUMENES = re.compile("|".join((
    r"\d+% tests passed.*", r"test result: .*", r"(?:Passed|Failed)!\s+-.*", r"Tests run: \d+, Failures: \d+.*",
    r"Tests?:\s+\d+.*(?:passed|failed).*", r"=+ .*(?:passed|failed|error).* =+", r"^(?:ok|FAIL)\s+\S+.*",
)), re.M)


def extracto(texto, limite=1500, antes=3, despues=6, marcas_max=8, final=8):
    """Texto corto con la causa raíz primero. `limite` en caracteres (lo que llega al modelo)."""
    lineas = [x.rstrip() for x in (texto or "").splitlines()]
    while lineas and not lineas[-1].strip():
        lineas.pop()
    if not lineas:
        return "(sin salida)"
    if sum(len(x) + 1 for x in lineas) <= limite:
        return "\n".join(lineas)
    tomadas, partes = set(), []
    marcadas = [i for i, x in enumerate(lineas) if MARCAS.search(x)]
    if marcadas:
        ini = max(0, marcadas[0] - antes)
        fin = min(len(lineas), marcadas[0] + despues + 1)
        partes.append(("Primer error", list(range(ini, fin))))
        tomadas.update(range(ini, fin))
        otras = [i for i in marcadas[1:] if i not in tomadas][:marcas_max]
        if otras:
            partes.append(("Otros errores", otras))
            tomadas.update(otras)
    cola = [i for i in range(max(0, len(lineas) - final), len(lineas)) if i not in tomadas]
    resumen = [i for i, x in enumerate(lineas) if RESUMENES.search(x) and i not in tomadas and i not in cola][-2:]
    if resumen:
        partes.append(("Resumen", resumen))
    if cola:
        partes.append(("Final", cola))
    out = []
    for titulo, indices in partes:
        bloque = [f"[{titulo}]"] + [lineas[i][:240] for i in indices]
        out.append("\n".join(bloque))
    texto_final = "\n".join(out)
    if len(texto_final) > limite:  # se recorta lo último (el final), nunca la causa raíz
        texto_final = texto_final[:limite - 30].rstrip() + "\n[… recortado]"
    omitidas = len(lineas) - len(tomadas) - len(cola) - len(resumen)
    return texto_final + (f"\n[{omitidas} renglones más en la salida completa]" if omitidas > 0 else "")
