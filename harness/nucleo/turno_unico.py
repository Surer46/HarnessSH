"""Un solo supervisor por cola. El que arranca toma un candado del sistema sobre <datos>/estado/supervisor.lock y lo
conserva mientras vive; Windows lo suelta solo si el proceso muere, así que nunca queda uno viejo estorbando. Se toma
antes de crear el Supervisor: al crearse ya devuelve tareas a la cola, y eso pisaría al que está trabajando.
"""
import os

_tomados = {}  # carpeta de datos -> archivo abierto: cerrarlo soltaría el candado
LEJOS = 4096   # el byte que se bloquea: lejos del número de proceso, para que otro pueda leerlo


def tomar(datos):
    """None si esta cola queda a cargo de este proceso; si ya la lleva otro, su número de proceso («?» si no se sabe)."""
    datos = os.path.abspath(datos)
    if datos in _tomados:
        return None
    os.makedirs(os.path.join(datos, "estado"), exist_ok=True)
    # Sin búfer: con él, leer el número de proceso leería de más y tropezaría con el byte bloqueado.
    f = open(os.path.join(datos, "estado", "supervisor.lock"), "a+b", buffering=0)
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(LEJOS)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        pid = f.read(20).decode("ascii", "replace").strip() or "?"
        f.close()
        return pid
    f.truncate(0)
    f.write(str(os.getpid()).encode())
    _tomados[datos] = f
    return None


def aviso(pid):
    return (f"Ya hay un harness abierto con esta cola (proceso {pid}). Dos a la vez lanzarían la misma tarea dos veces: "
            "usa la ventana que ya está abierta, o ciérrala antes de abrir esta. Los demás comandos (cola, pendientes, "
            "cuota...) funcionan igual.")
