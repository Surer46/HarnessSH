# flujo · harness multiagente

Un orquestador escribe tareas; el harness las reparte entre ejecutores de IA (Gemini, Claude, OpenCode, cualquier CLI
declarada, o directo por API con MECAI: Anthropic, Gemini, OpenAI, LM Studio y otras), cada uno en su git worktree, verifica con las pruebas del proyecto, reintenta, audita y lo muestra todo en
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
| `harness/nucleo/` | El supervisor (`supervisor.py`, el bucle), sus comandos (`comandos.py`), las tareas en Markdown (`tareas.py`), la cuota (`cuota.py`), las lecciones (`lecciones.py`), la cola en SQLite (`db.py`), las auditorías (`auditoria.py`), la actualización en caliente (`recarga.py`), el mantenimiento: diagnóstico, uso y horario (`mantenimiento.py`), la publicación en GitHub (`publicar.py`) y los satélites del mini harness (`satelites.py`) |
| `harness/ejecutores/` | Un turno de un ejecutor (`ejecutor.py`), un adaptador por CLI (`adaptadores.py`) y la CLI falsa (`falso_cli.py`) |
| `harness/api/` | MECAI, los ejecutores por API, sin CLI: el turno, los protocolos, las herramientas con sus permisos y las claves cifradas |
| `harness/mecanico/` | El ejecutor mecánico: corre comandos sin IA (`mecanico_cli.py`), extrae la causa raíz de salidas largas (`extracto.py`) y arma tiras comparativas de capturas (`tira.py`) |
| `harness/verificacion/` | La batería de pruebas del proyecto (`verificar.py`) |
| `harness/interfaz/` | La interfaz de Textual (`app.py`) |
| `harness/hooks/` | Hooks de Claude Code: la muestra de imágenes (`limite_lecturas.py`) y la autonomía del orquestador (`orquestador.py`: fin de turno y `esperar`) |
| `config/` | Lo que leen las CLIs: instrucciones base (`instrucciones/base.md`) y el plugin «caveman» de AGY |
| `docs/` | `INSTALAR.md` (instalar y usar), `flujo-autonomo.md` (el protocolo), `ARQUITECTURA.md` (cómo está hecho), `PLAN-mecanizacion.md` (próximo paso propuesto) |
| `pruebas/` | Las pruebas del harness, con ejecutores falsos |

Los datos de cada proyecto (`config.json`, `flujo.db`, `estado/`, `logs/`, `entrada/`) van en su carpeta de datos, nunca
en el código ni en git.
