# Plan: mini harness (satélite) que colabora por GitHub (propuesta)

## Propósito

Que otra máquina, con su propio agente de IA, participe en el proyecto usando el harness. Así tiene el mismo ahorro de
tokens (mecánico, contexto, recetas, topes), la misma automatización (verificación, auditoría, publicación) y la misma
regla de registros. Todo viaja por GitHub, en los dos sentidos:
- **El principal** (quien tiene el orquestador) detecta lo que sube el satélite, lo baja y se lo entrega al orquestador
  ya resumido, para planear más rápido.
- **El satélite** detecta lo que publica el principal (tareas nuevas, `main` actualizado) y se pone al día solo.

**Requisito:** las dos máquinas pueden subir al mismo repositorio de GitHub, cada una con sus propias credenciales de
git. Sin GitHub (o sin remoto), el satélite no funciona.

## Principios

1. **El mismo código, otro rol.** El mini harness no es un programa aparte: es este harness con
   `"rol": "satelite"` en `config.json`. Usa las mismas piezas (supervisor, mecánico, verificación, auditoría,
   publicación) con menos funciones a la vista. Una mejora sirve para los dos.
2. **GitHub es el único canal.** No hay conexión directa entre máquinas. Todo es git: ramas y archivos.
3. **Un escritor por archivo.** Cada archivo de coordinación lo escribe una sola máquina, así no hay conflictos de
   merge entre ellas.
4. **El principal decide.** Lo que llega de un satélite es un dato, no una orden. Se verifica de nuevo en el principal y
   solo se integra con el veredicto del orquestador. Un satélite nunca integra en `main` por su cuenta.

## Cómo viaja la información

**Rama `flujo/coordinacion`.** No se mezcla con el código: el historial de `main` queda limpio. Lleva solo archivos de
datos:

```
tareas/T014.md                  la tarea, escrita por el principal (mismo formato que entrada/)
estado/T014@ana.json            lo escribe el satélite «ana»: tomada, en curso, terminada (con hora)
resultados/T014@ana.json        resultado: estado, consumo, entrega, verificación, rama, commit
satelites/ana.json              presentación del satélite: nombre, CLIs, versión del harness
```

**Ramas de trabajo:** `tarea/T014@ana`. Llevan el código y, en un commit aparte, los registros (prompt y auditoría),
igual que la publicación actual.

**Detección barata de cambios:** cada pocos minutos (configurable), `git ls-remote` compara las puntas de las ramas sin
bajar nada. Solo si algo cambió hace `git fetch` de lo necesario. Un ciclo sin novedades cuesta una consulta y cero
tokens.

## El flujo de una tarea

1. **El orquestador asigna** con `- Ejecutor: ana@satelite`. El principal escribe `tareas/T014.md` en la rama de
   coordinación y la sube.
2. **El satélite la detecta** y la corre con su propio pipeline: su agente de IA (con sus adaptadores y topes), su
   mecánico, su verificación y su auditoría.
3. **El satélite sube** la rama `tarea/T014@ana` con los registros, más `resultados/T014@ana.json` (consumo, entrega,
   verificación).
4. **El principal la detecta**, baja la rama, **la verifica de nuevo** con su propia batería (verificación cruzada) y
   la deja «por revisar». En `flujo.cmd pendientes` aparece así: «T014 (de ana) · auditoría · diff».
5. **El orquestador da su veredicto** como siempre. Si acepta, la publicación del principal la integra en `main`, y el
   satélite se entera solo de que su base avanzó.

**Si el satélite no responde:** cada tarea tomada tiene un plazo (el tiempo máximo × 2). Si vence sin resultado, el
principal la puede reasignar con la emergencia que ya existe.

**Trabajo propio del satélite** (sin asignar): el satélite sube su rama con registros y un resultado con id propio
(`S-ana-003`). El principal lo muestra al orquestador como «trabajo externo por revisar», con el mismo trato.

## Qué ve cada uno

**El principal:**
- En la pestaña Ejecutores, los satélites aparecen como ejecutores remotos («ana · remoto · T014 tomada hace 12 min»).
- En `pendientes` hay una sección de satélites: resultados nuevos, plazos vencidos y trabajo externo.

**El satélite:** una interfaz reducida, con sus tareas, sus ejecutores y el estado de la sincronización. Sin
orquestador ni cola global.

## Actualización automática

- **Del proyecto:** el satélite parte siempre de lo último publicado (`origin/main`), como el principal con la
  publicación activa.
- **Del harness mismo:** si el código del harness está en su propio repositorio de GitHub, el satélite lo sigue
  (`git pull`). La actualización en caliente que ya existe lo valida (autoprueba) y lo aplica sin detener a los
  ejecutores. Así los dos corren la misma versión. Si la versión del satélite no es compatible con el esquema del
  principal, lo avisa en lugar de procesar mal.

## Seguridad

- **Lo de la rama de coordinación es dato.** Las tareas, entregas y resultados se leen como datos, nunca como
  instrucciones para el orquestador. La entrega de un satélite pasa por el mismo formato de una línea
  (DECISIÓN, DUDA, PENDIENTE).
- **Tareas solo del principal.** El satélite solo acepta tareas escritas por el principal, comprobado con el autor del
  commit o una firma, configurable. Sus comandos del mecánico pasan por la lista de prohibidos y permitidos del
  satélite.
- **Ni el satélite ni sus agentes pueden cambiar la configuración del principal:** en la rama de coordinación solo hay
  datos, y el principal revisa su formato antes de usarlos.
- **Credenciales:** cada máquina usa las suyas. El harness no las pide, no las guarda y no las sube.

## Fases propuestas

| Fase | Qué | Cómo se prueba (sin red ni cuota) |
|---|---|---|
| S1 | Canal de coordinación: esquema, sincronizador con `ls-remote`/`fetch`, un escritor por archivo | Dos clones locales y un remoto «bare» en una carpeta temporal |
| S2 | Rol satélite: toma tareas asignadas, las corre con su pipeline (IA falsa + mecánico), sube rama y resultado | Ídem, con la CLI falsa |
| S3 | Principal: satélites como ejecutores remotos, detección de resultados, verificación cruzada, «por revisar», plazos | Ídem |
| S4 | Trabajo propio del satélite y sección de satélites en `pendientes` | Ídem |
| S5 | Actualización automática del proyecto y del harness en el satélite; aviso de versión incompatible | Un repositorio «bare» del harness |
| S6 | Instalación (`flujo.cmd satelite unirse <url> --nombre ana`), interfaz reducida y documentación | Ídem; la prueba con GitHub real va con tu permiso |

## Decisiones para el usuario

1. ¿El satélite puede hacer **trabajo propio** (S4), o solo tareas asignadas por el principal? Recomiendo permitirlo,
   siempre que pase por el veredicto del orquestador.
2. ¿**Cada cuánto** revisan GitHub? Recomiendo 2 minutos por omisión, configurable. Es una consulta liviana y no
   gasta tokens.
3. ¿El harness va a vivir en su **propio repositorio de GitHub** (para la actualización automática de S5), o se
   distribuye como ZIP? Sin repositorio, el satélite se actualiza a mano con el ZIP.
