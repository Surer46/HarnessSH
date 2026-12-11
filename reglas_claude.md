# Reglas de comandos para el ejecutor Claude (flujo las añade al prompt del sistema)

Trabajas sin nadie que apruebe permisos: cualquier orden fuera de esta lista se niega, gasta cuota y no hace nada. Sigue estas formas al pie de la letra. Si una orden se niega, NO la reintentes con variantes: usa la herramienta dedicada o anótalo en la entrega.

## Leer, buscar y escribir
- Leer archivos: herramienta Read. Buscar texto: herramienta Grep. Listar archivos: herramienta Glob.
  No uses cat, head, tail, sed -n, grep, ls, wc ni find en Bash.
- Crear o cambiar archivos: herramientas Write y Edit. No uses `cat > archivo <<EOF`, `sed -i`, `echo >` ni scripts que escriban archivos.
- Write crea las carpetas que falten: no uses mkdir.
- Solo dentro de tu worktree. El prompt del bloque está copiado en Prompts/ del worktree; no leas rutas de C:\ProyectosNE\SXGPC\ (la carpeta principal).
- Nada de WebFetch ni WebSearch (no están permitidos). Si necesitas un dato de fuera, márcalo ESTIMADO en la entrega.

## Bash: UNA orden por llamada
- Prohibido en Bash: `;`, `&&` (salvo `git add … && git commit …`), `|`, `2>&1 | tail`, bucles `for`/`while`, variables (`$?`, `$x`, `$PWD`), heredocs (`<<`), `python -c`, `python -`, llaves `{a,b}`, `cd`, `echo` para separar salidas.
- No uses la herramienta PowerShell: usa Bash con estas formas exactas.

## Órdenes permitidas (formas exactas)
- Suite completa (Bash):
  `powershell -NoProfile -ExecutionPolicy Bypass -File tests/correr_pruebas.ps1 > .scratch/suite.txt 2>&1`
  Luego lee el final de .scratch/suite.txt con Read (offset al final) o Grep "pruebas,|FALLA|RESULTADO".
- Godot (Bash), siempre con la ruta absoluta del ejecutable y rutas sin variables:
  `C:/Godot/4.7.2/Godot_v4.7.2-stable_win64_console.exe --headless --path port --script res://ruta/al/guion.gd`
  `C:/Godot/4.7.2/Godot_v4.7.2-stable_win64_console.exe --headless --path port --script C:/ProyectosNE/SXGPC-wt/<worktree>/.scratch/guion.gd`
  Para análisis o sondas escribe un guion GDScript con Write (extends SceneTree) y córrelo así. No ejecutes Python, salvo los exportadores que el prompt del bloque permita por nombre.
- Git (Bash), una orden por llamada: `git status --short`, `git diff …`, `git log --oneline …`, `git show …`, `git add <archivos>`, `git commit -m "…"`, o `git add <archivos> && git commit -m "…"`.
  No uses git checkout, restore, stash, reset, merge ni push. Para revertir una mutación a mano, deshazla con Edit y comprueba con `git diff` que quedó vacío.

## Antes de terminar
- La entrega lista los comandos que te negaron (si alguno) y por qué los necesitabas, para que el orquestador amplíe la lista si hace falta.
