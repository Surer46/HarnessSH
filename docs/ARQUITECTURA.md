# Arquitectura de HiveAI

## Capas

Cada capa solo usa las de abajo. Ninguna usa la interfaz.

```
flujo.py                       punto de entrada: elige el comando y lanza la parte que corresponde
  │
  ├── harness/interfaz/app.py              muestra y manda (Textual); la lógica es del supervisor
  │
  ├── harness/nucleo/comandos.py           los comandos de la cola: pendientes, veredicto, publicar, cuota, ronda...
  │
  ├── harness/nucleo/supervisor.py         el bucle: reparte, lanza, vigila, verifica, reintenta, audita, topes
  │     ├── tareas.py                      leer y encolar tareas (Markdown), ejecutores y sus nombres, la entrega
  │     ├── cuota.py                       reconocer la falta de cuota y cuándo vuelve
  │     ├── lecciones.py                   lecciones propuestas y su decisión
  │     ├── tanda.py                       cuándo se llama al orquestador: cada entrega o en tandas, y qué trae el aviso
  │     ├── relevo.py                      entregas juntas y cambio de sesión del orquestador (RELEVO.md)
  │     ├── ajustes.py                     los ajustes de la tecla c: qué hay, qué vale y en qué archivo se guarda
  │     ├── db.py                          cola, intentos, eventos, valores sueltos (SQLite)
  │     ├── auditoria.py                   la auditoría de cada tarea
  │     ├── turno_unico.py                 un solo supervisor por cola
  │     ├── recarga.py                     actualización en caliente
  │     ├── mantenimiento.py               revisar, nuevo-proyecto, uso y el horario (pausa, reanudar, extensión)
  │     ├── publicar.py                    integrar y subir lo aceptado a GitHub
  │     └── satelites.py                   mini harness: coordinación por GitHub entre máquinas
  │
  ├── harness/ejecutores/ejecutor.py       un turno de un ejecutor (otro proceso por turno)
  │     └── adaptadores.py                 lo que cambia de una CLI a otra
  │
  ├── harness/api/                         MECAI, un turno por API: api_cli.py (el turno), clientes.py (los dos
  │                                        protocolos), herramientas.py (archivos, comandos y permisos), claves.py
  │                                        (cifradas, fuera del proyecto), proveedores.py, alta.py y dia.py (límites diarios)
  │
  ├── harness/mecanico/                    comandos sin IA (mecanico_cli.py, lanzado como una CLI más), extracto.py y
  │                                        tira.py (tiras comparativas de capturas)
  │
  ├── harness/verificacion/verificar.py    la batería del proyecto (otro proceso); fila.py, el turno por orden de llegada
  │
  ├── harness/hooks/limite_lecturas.py     hook de Claude Code: corta la muestra de imágenes
  ├── harness/hooks/orquestador.py         despertador y fin de turno: al orquestador se le llama solo con algo suyo
  │
  └── harness/comun/                       configuracion.py (une config.json y ajustes/), ui.py (paleta, horario), estilo.py (dibujo), rutas.py,
                                           tiempos.py, memoria.py (la de la PC) y consola.py (textos que cmd.exe corta)
```

## Procesos

- **La interfaz** (o `flujo.cmd correr`) corre el supervisor en un hilo. `flujo.py` la vuelve a lanzar cuando sale con
  el código 75: la actualización en caliente.
- **Cada turno** es un proceso aparte: `python -m harness.ejecutores.ejecutor`. Ese proceso lanza la CLI de IA y
  escribe tres cosas:
  - `logs/<cli>-<tarea>-<intento>-<hora>.jsonl`: el registro, que la interfaz sigue en vivo;
  - `estado/<cli>-<tarea>.vivo.json`: el latido, cada segundo;
  - `estado/<cli>-<tarea>.json`: el resultado.
- **Cada verificación** es otro proceso: `python -m harness.verificacion.verificar`.
- **Lanzamiento:** las partes se lanzan como módulos con la raíz en `PYTHONPATH` (`rutas.comando()` y
  `rutas.entorno()`), así funcionan desde cualquier carpeta.

## Dónde se extiende

| Para | Dónde |
|---|---|
| Otra CLI de IA, sin escribir código | `flujo.cmd cli-agregar` (adaptador genérico de `adaptadores.py`) |
| Otra CLI con herramientas y consumo a la vista | Un adaptador propio en `harness/ejecutores/adaptadores.py`, registrado en `ADAPTADORES` |
| Otro proveedor de API compatible | Nada: `api-agregar <nombre> --url ...`. Para que sea de los conocidos, `harness/api/proveedores.py` |
| Otro protocolo de API | Un cliente en `harness/api/clientes.py` |
| Otro tiempo límite | `harness/comun/tiempos.py` (tabla `TIEMPOS`); `revisar` lo muestra solo |
| Otro tope o límite | `limites` en `config.json`; se aplica en `supervisor.py` (`_revisar_topes_del_dia`, `_vigilar_turno`) |
| Otra pestaña o panel | `harness/interfaz/app.py` (lee la base y los registros; no decide nada) |
| Otro ajuste en la pantalla de la tecla `c` | `harness/nucleo/ajustes.py` (`_generales` o `_de_ejecutor`) |
| Otra columna en la auditoría | `harness/nucleo/auditoria.py` (`armar`) |
| Otro comando de `flujo.cmd` | `main()` de `comandos.py` (cola, ejecutores, cuota, rondas), `mantenimiento.py` (diagnóstico, horario) o `SCRIPTS` en `flujo.py` |

## Compatibilidad

- **`flujo.py` sigue en la raíz.** Los lanzadores `flujo.cmd` de los proyectos no cambian.
- **`flujo.cmd tablero <comando>`** sigue funcionando para `revisar`, `nuevo-proyecto`, `uso`, `pausa`, `reanudar`,
  `extension` y `fin-extension`.
- **Rutas relativas en `config.json`:** una ruta relativa, como `reglas_sistema: "reglas_claude.md"`, se busca en la
  carpeta de datos del proyecto y luego en `config/`. Las reglas de cada proyecto van en sus datos, no en el harness.
- **Quitado en la 3.1 (2026-12-11), del flujo por bloques anterior al supervisor:**
  - el tablero de `tasks.js` (`dispatch.py`), con sus comandos `evento`, `ronda`, `ejecutor`, `para-ti`, `esperar`,
    `fila` y `detener`;
  - el estado en vivo de las sesiones interactivas de Claude (`flujo.cmd hook`, `sesion.py`);
  - los hooks del orquestador `aviso-fin` y `no-parar`.

  Un `settings.json` que todavía llame a esos hooks debe quitarlos. Lo que seguía haciendo falta pasó a
  `mantenimiento.py`.
- **Vuelto en la 3.2.1:** lo que hacían `no-parar` y `aviso-fin` (que el orquestador no se detenga ni pregunte
  mientras haya trabajo suyo, y que lo despierten), adaptado al supervisor: `hooks/orquestador.py`
  (`flujo.cmd orquestador --instalar`, `flujo.cmd esperar`).
