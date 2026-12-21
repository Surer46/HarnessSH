r"""«hiveai»: un solo comando para todos los proyectos, desde cualquier carpeta.

  flujo.cmd instalar-cli            deja hiveai.cmd en %USERPROFILE%\.hiveai\bin y agrega esa carpeta a tu PATH (el de tu
                                    usuario; no pide administrador). Rige en las terminales que abras después.
  flujo.cmd instalar-cli --quitar   lo deshace.

  hiveai <comando> ...              lo mismo que flujo.cmd, para el proyecto de la carpeta donde estás (o la que la contiene)
  hiveai --proyecto <carpeta> ...   para otro
  hiveai --version

Cada proyecto corre con su propia copia del harness: hiveai solo la encuentra. Un proyecto es una carpeta con config.json y
flujo.py (la copia portátil, «<proyecto>\flujo»), o con config.json y flujo.cmd (los datos de un proyecto que usa el código de
otra carpeta).
"""
import os
import subprocess
import sys

CARPETA = os.path.join(os.path.expanduser("~"), ".hiveai", "bin")
LANZADOR = """@echo off
rem HiveAI: el comando hiveai. Busca el proyecto de la carpeta actual y usa su copia del harness.
setlocal
set "PY=python"
where python >nul 2>nul || set "PY=py -3"
%PY% "{flujo}" hiveai %*
"""


def es_proyecto(d):
    return os.path.isfile(os.path.join(d, "config.json")) and (
        os.path.isfile(os.path.join(d, "flujo.py")) or os.path.isfile(os.path.join(d, "flujo.cmd")))


def buscar(desde):
    """La carpeta de datos del proyecto de `desde` (o de una que la contenga), o None."""
    d = os.path.abspath(desde)
    while True:
        for x in (d, os.path.join(d, "flujo")):
            if es_proyecto(x):
                return x
        padre = os.path.dirname(d)
        if padre == d:
            return None
        d = padre


def correr(args):
    """Lo que hace «hiveai»: busca el proyecto y le pasa la orden a su copia. Devuelve el código de salida."""
    from harness.comun import ui
    if args[:1] in (["--version"], ["-V"]):
        print(f"HiveAI {ui.VERSION} (el comando; cada proyecto dice la suya con «hiveai version»)")
        return 0
    lugar = os.getcwd()
    if args[:1] == ["--proyecto"]:
        if len(args) < 2:
            print("falta la carpeta: hiveai --proyecto <carpeta> <comando>", file=sys.stderr)
            return 2
        lugar, args = args[1], args[2:]
    datos = buscar(lugar)
    if not datos:
        print(f"No hay un proyecto HiveAI en {os.path.abspath(lugar)} ni en las carpetas que la contienen. Entra en la "
              "carpeta del proyecto o usa «hiveai --proyecto <carpeta> <comando>».", file=sys.stderr)
        return 2
    env = dict(os.environ, FLUJO_DATOS=datos)
    if os.path.isfile(os.path.join(datos, "flujo.py")):
        orden = [sys.executable, os.path.join(datos, "flujo.py"), *args]
    else:
        orden = ["cmd", "/c", os.path.join(datos, "flujo.cmd"), *args]
    try:
        return subprocess.run(orden, env=env).returncode
    except KeyboardInterrupt:
        return 130


# ----------------------------------------------------------------------------------------------- instalar
def _path_usuario():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
        try:
            valor, tipo = winreg.QueryValueEx(k, "Path")
        except FileNotFoundError:
            valor, tipo = "", winreg.REG_EXPAND_SZ
    return valor, tipo


def _poner_path(valor, tipo):
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "Path", 0, tipo, valor)
    # Avisa a Windows: las terminales que se abran después ya lo ven.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 0x2, 5000, ctypes.byref(ctypes.c_ulong()))


def instalar(raiz, carpeta=CARPETA, quitar=False, tocar_path=True):
    """Deja (o quita) hiveai.cmd y la carpeta en el PATH del usuario. Devuelve un texto."""
    if os.name != "nt":
        raise ValueError("instalar-cli es para Windows; en otro sistema, un alias a «python <harness>/flujo.py hiveai»")
    lanzador = os.path.join(carpeta, "hiveai.cmd")
    valor, tipo = _path_usuario() if tocar_path else ("", None)
    partes = [x for x in valor.split(";") if x]
    esta = any(os.path.normcase(os.path.expandvars(x)).rstrip("\\") == os.path.normcase(carpeta) for x in partes)
    if quitar:
        if os.path.exists(lanzador):
            os.remove(lanzador)
        if esta and tocar_path:
            _poner_path(";".join(x for x in partes if os.path.normcase(os.path.expandvars(x)).rstrip("\\")
                                 != os.path.normcase(carpeta)), tipo)
        return "hiveai quitado" + (" (y su carpeta del PATH)" if esta else "")
    os.makedirs(carpeta, exist_ok=True)
    with open(lanzador, "w", encoding="ascii", errors="replace", newline="\r\n") as f:
        f.write(LANZADOR.format(flujo=os.path.join(raiz, "flujo.py")))
    if not esta and tocar_path:
        _poner_path(";".join(partes + [carpeta]), tipo)
    return (f"hiveai listo en {lanzador}" + ("" if esta else f"; {carpeta} quedó en tu PATH")
            + ". Abre una terminal nueva y prueba «hiveai version» dentro de un proyecto. Usa el harness de "
            f"{raiz} para buscar; cada proyecto corre con su propia copia.")
