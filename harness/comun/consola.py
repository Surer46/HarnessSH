"""Saber si cmd.exe cortó la orden. Un .cmd recibe sus argumentos hasta el primer salto de línea: lo demás se pierde sin
aviso, y una nota de 15 renglones quedaba en uno. Aquí se mira la línea completa con la que se abrió ese cmd.exe."""
import ctypes
import os


def _info(pid):
    """(número del padre, línea de comando) de un proceso, o (0, "")."""
    from ctypes import wintypes
    k, nt = ctypes.windll.kernel32, ctypes.windll.ntdll
    k.OpenProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    nt.NtQueryInformationProcess.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
                                             ctypes.POINTER(ctypes.c_ulong))
    h = k.OpenProcess(0x1000, False, pid)  # solo consultar
    if not h:
        return 0, ""
    try:
        basica, largo = (ctypes.c_void_p * 6)(), ctypes.c_ulong()
        if nt.NtQueryInformationProcess(h, 0, basica, ctypes.sizeof(basica), ctypes.byref(largo)):
            return 0, ""
        padre = int(basica[5] or 0)
        buf = ctypes.create_string_buffer(140000)
        if nt.NtQueryInformationProcess(h, 60, buf, len(buf), ctypes.byref(largo)):  # 60: su línea de comando
            return padre, ""
        bytes_texto = ctypes.c_ushort.from_buffer(buf).value
        inicio = 2 * ctypes.sizeof(ctypes.c_void_p)  # después de la cabecera UNICODE_STRING
        return padre, buf.raw[inicio:inicio + bytes_texto].decode("utf-16-le", "replace")
    finally:
        k.CloseHandle(h)


def perdido():
    """Lo que cmd.exe dejó fuera de la orden (desde el primer salto de línea), o ""."""
    if os.name != "nt":
        return ""
    try:
        pid = os.getpid()
        for _ in range(4):  # entre medio puede estar el lanzador de un entorno virtual
            pid, _orden = _info(pid)
            if not pid:
                return ""
            orden = _info(pid)[1]
            if "cmd" in orden.split(".exe")[0].lower() and "flujo.cmd" in orden.lower():
                resto = orden[orden.lower().index("flujo.cmd"):]
                return resto.partition("\n")[2].strip(' \r\n"')
    except (AttributeError, OSError, ValueError):
        pass
    return ""
