# flujo · harness multiagente

Un orquestador escribe tareas; el harness las reparte entre ejecutores de IA (Gemini, Claude, OpenCode o cualquier CLI
declarada), cada uno en su git worktree, verifica con las pruebas del proyecto, reintenta, audita y lo muestra todo en
una interfaz de terminal.

```powershell
& '<proyecto>\flujo\flujo.cmd'          # la interfaz (arranca el supervisor)
& '<proyecto>\flujo\flujo.cmd' demo     # la interfaz con ejecutores falsos (sin cuota)
& '<proyecto>\flujo\flujo.cmd' pruebas  # las pruebas del harness (sin IA)
```

## Dónde está cada cosa

| Carpeta | Qué hay |
|---|---|
| `flujo.py`, `flujo.cmd` | Punto de entrada único: todos los comandos pasan por aquí |
| `harness/comun/` | Configuración, paleta y horario (`ui.py`), dibujo en la terminal (`estilo.py`), rutas (`rutas.py`) |
| `harness/nucleo/` | El supervisor (`supervisor.py`), la cola en SQLite (`db.py`), las auditorías (`auditoria.py`), la actualización en caliente (`recarga.py`), la publicación en GitHub (`publicar.py`) y los satélites del mini harness (`satelites.py`) |
| `harness/ejecutores/` | Un turno de un ejecutor (`ejecutor.py`), un adaptador por CLI (`adaptadores.py`) y la CLI falsa (`falso_cli.py`) |
| `harness/mecanico/` | El ejecutor mecánico: corre comandos sin IA (`mecanico_cli.py`) y extrae la causa raíz de salidas largas (`extracto.py`) |
| `harness/verificacion/` | La batería de pruebas del proyecto (`verificar.py`) |
| `harness/interfaz/` | La interfaz de Textual (`app.py`) |
| `harness/hooks/` | Hooks de Claude Code: estado de sesiones (`sesion.py`), muestra de imágenes (`limite_lecturas.py`) y los del flujo anterior |
| `harness/legado/` | El tablero anterior (`dispatch.py`) |
| `config/` | Lo que leen las CLIs: instrucciones base (`instrucciones/base.md`), reglas de comandos para Claude y el plugin «caveman» de AGY |
| `docs/` | `INSTALAR.md` (instalar y usar), `flujo-autonomo.md` (el protocolo), `ARQUITECTURA.md` (cómo está hecho), `PLAN-mecanizacion.md` (próximo paso propuesto) |
| `pruebas/` | Las pruebas del harness, con ejecutores falsos |

Los datos de cada proyecto (`config.json`, `flujo.db`, `estado/`, `logs/`, `entrada/`) van en su carpeta de datos, nunca
en el código ni en git.
