# Plan: mecanizar lo que no necesita IA (Fase 7, implementada el 2026-12-10)

_Cómo se usa: «El mecánico» en `INSTALAR.md`. La pieza 7 mide corridas y tiempo; los tokens ahorrados no se
estiman todavía._

_Revisado el 2026-12-10 con observaciones de Gemini: el extracto toma primero la causa raíz, el orden entre los
arreglos y la caché queda fijo, y la caché se activa solo donde se declara (con dependencias fuera de git)._

**Objetivo:** que los ejecutores de IA no gasten cuota en trabajo mecánico. Ese trabajo es correr comandos, esperar a
que terminen, leer salidas largas, juntar contexto y arreglar formato. Lo hace un **ejecutor mecánico**, sin IA y sin
tokens. A la IA solo le llega el resultado, ya resumido.

## De dónde sale el gasto hoy

Cada vez que un ejecutor de IA corre un comando, paga tres veces:

1. **La llamada a la herramienta.** En cada vuelta, la CLI vuelve a procesar todo el contexto: con 100 mil tokens de
   contexto, 10 comandos son cerca de 1 millón de tokens releídos.
2. **La salida completa.** Un log de compilación o de pruebas puede ser de miles de renglones.
3. **La espera.** Mientras compila, la sesión sigue abierta y a veces la CLI sondea el estado.

Lo que no requiere criterio (compilar, correr pruebas, listar, buscar, formatear, regenerar archivos) lo puede hacer
el harness.

## Piezas

### 1. Ejecutor mecánico (tareas de tipo «comando»)
- **Qué es:** un ejecutor más en la lista, «Mecánico», pero sin CLI de IA. Ejecuta comandos de la cola en el
  worktree, con tiempo máximo, y guarda la salida completa en `logs/`.
- **Cómo se escribe una tarea mecánica** (el orquestador, en `entrada/`, como siempre):
  ```
  # Regenerar los protos
  - Tipo: comando
  - Archivos: proto/
  ```bash
  python tools/gen_protos.py
  ```
  ```
- **Resultado:** código de salida, duración y un **extracto** de la salida (ver abajo). Pasa por verificación y
  auditoría como cualquier tarea, con consumo **0 tokens**.
- **Extracto: nunca solo el final.** En compiladores y pruebas (CMake, C++, pytest, Godot), el final suele ser un
  resumen genérico («12 failed») o errores en cascada, y la causa raíz queda arriba. El extracto junta, en este orden:
  1. el **primer bloque de error**, con unas líneas de contexto;
  2. los **renglones que reconoce la herramienta**: `error:` en C/C++ y CMake, `FAILED` y `E ` en pytest,
     `SCRIPT ERROR` en Godot y sus equivalentes en cargo, dotnet o Jest;
  3. las **últimas líneas** con el resumen.

  Se apoya en los reconocedores que ya tiene `verificar.py`, uno por herramienta. Una herramienta sin reconocedor
  igual recibe el primer bloque de error más el final.
- **En la interfaz:** aparece en la lista de ejecutores con un icono propio. Sus «acciones» son los comandos.

### 2. Dependencias: la IA recibe el resultado, no la tarea
- **Cómo se declara:** `- Depende de: T012` en la tarea de IA. Espera a que T012 (mecánica) termine.
- **Qué recibe la IA:** el **extracto** del resultado dentro de su prompt (unos 800-1500 caracteres, con la causa
  raíz primero), más la ruta del log completo por si de verdad lo necesita.
- **Ejemplo:** «correr la batería completa» (mecánica) → «arreglar lo que falló» (IA). La IA recibe solo la lista de
  pruebas que fallaron, no los 5 000 renglones del log.

### 3. Contexto preparado antes del turno
- **Cómo se declara:** `- Contexto: git log -5 --oneline; pytest --co -q tests/caja` en una tarea de IA.
- **Qué pasa:** el mecánico corre esos comandos antes de lanzar a la IA y le pone el resultado en el prompt. Le ahorra
  las primeras vueltas de «ver qué hay».
- **Recetas de contexto** en `config.json` para no repetir: `"contexto": {"python": ["pytest --co -q"],
  "git": ["git log -5 --oneline", "git status --short"]}`.

### 4. Arreglos automáticos después del turno
- **Qué es:** `"post": ["ruff format .", "eslint --fix"]` en `config.json`. Se corren después de cada turno de IA y
  antes de verificar.
- **Si la verificación falla solo por formato o lint:** el mecánico corre el arreglo y vuelve a verificar, sin
  reintentar con IA. Un reintento de IA por una coma cuesta un turno entero.
- **Orden fijo:**
  1. turno de la IA;
  2. arreglos (`post`);
  3. recalcular el árbol de git;
  4. consultar la caché o verificar;
  5. commit.

  La clave de la caché es siempre la del árbol ya formateado. Lo que cambie el formateo entra en la medición del turno
  y en la auditoría como «arreglo automático», así nada queda suelto en el worktree.

### 5. Recetas con nombre
- **Qué es:** secuencias frecuentes en `config.json`, por ejemplo
  `"recetas": {"limpiar-build": ["cmake --build build --target clean", "cmake --build build"]}`.
- **Cómo se usa:** el orquestador la encola con un comando corto, `flujo.cmd receta limpiar-build`, sin escribir los
  pasos.

### 6. Caché de resultados
- **Qué hace:** si el mismo comando ya corrió sobre el mismo árbol (mismo «tree» de git, que el harness ya calcula),
  reutiliza el resultado.
- **Para qué:** evita correr dos veces la batería si nada cambió (por ejemplo, entre la verificación y la auditoría).
- **Desactivada por omisión; se activa receta por receta.** Un acierto falso de la caché («pasó» sin haber corrido)
  es peor que correr dos veces. Muchos fallos dependen de estado fuera de git: la carpeta `.godot/` en Godot, cachés
  de compilación o variables de entorno.
- **Dependencias externas:** al activarla, la receta declara de qué más depende, y eso entra en la clave:
  ```json
  "recetas": {"pruebas-godot": {"pasos": ["godot --headless -s tests/run.gd"],
                                "cache": {"incluye": [".godot/", "env:GODOT_BIN"]}}}
  ```
  Las carpetas cuentan por su contenido aunque git las ignore, y `env:` por el valor de la variable.

### 7. Medición del ahorro
- **Qué registra:** las ejecuciones mecánicas y su tiempo en la base. La auditoría y la interfaz lo muestran
  («3 comandos mecánicos · 4 min»).
- **Qué no se inventa:** los tokens ahorrados no se pueden medir de verdad; se puede estimar con el tamaño de las
  salidas que no llegaron a la IA, y se marcaría como estimación.

## Seguridad
- **Origen de los comandos:** solo de lo que escribe el orquestador (`entrada/`) o de `config.json`. **Nunca** de la
  salida de un ejecutor de IA, para que una IA no se salte sus permisos pidiendo «corre esto» al mecánico.
- **Lista de permitidos** en `config.json` (`mecanico.permitidos`, con patrones). Lo que no esté en ella pasa a
  «Para ti».
- **Límites:** cada comando corre en el worktree de la tarea, con tiempo máximo y salida acotada en el registro.
- **Sin red ni instalaciones** por omisión: instalar paquetes o descargar sigue siendo decisión del usuario.

## Orden propuesto

| Paso | Qué | Ahorro esperado |
|---|---|---|
| 7.1 | Ejecutor mecánico y tareas «comando» (pieza 1) | Alto: compilar y probar sin IA |
| 7.2 | Dependencias con resultado resumido (pieza 2) | Alto: la IA no lee logs largos |
| 7.3 | Contexto preparado (pieza 3) | Medio: menos vueltas al empezar |
| 7.4 | Arreglos automáticos de formato (pieza 4) | Medio: menos reintentos de IA |
| 7.5 | Recetas y caché (piezas 5 y 6; caché solo donde se declare) | Bajo-medio: menos pasos para el orquestador |
| 7.6 | Medición (pieza 7) | Saber si funcionó |

Cada paso se prueba con el ejecutor falso y comandos reales del sistema (`python`, `git`), sin gastar cuota.

## Lo que no se puede mecanizar
- **Decidir qué cambiar en el código, interpretar un fallo nuevo o diseñar:** eso sigue siendo de la IA. El mecánico le
  da los datos listos.
- **Comandos interactivos** (que piden respuesta por teclado): se marcan como no mecanizables y van a «Para ti».
