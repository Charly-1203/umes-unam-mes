# 0010. Versionado de recetas

- **Estado:** Aceptado
- **Fecha:** 2026-12-06

## Contexto

La receta dice cómo se fabrica un producto: qué pasos, en qué estación, con qué parámetros y
límites. Las órdenes de trabajo y los registros de ejecución apuntan a la receta con la que se
produjeron, así que cambiar una receta ya usada alteraría la historia de piezas fabricadas.

Al mismo tiempo, los alumnos necesitan ajustar recetas durante las prácticas (un torque nuevo, un
paso extra) sin recapturarlas desde cero.

## Opciones consideradas

| Opción | Ventajas | Desventajas |
|---|---|---|
| Editar la receta en su lugar | Simple | Rompe la trazabilidad de lo ya fabricado |
| Guardar una copia de la receta en cada orden | La historia queda intacta | Duplica datos y no hay una versión "vigente" clara |
| Versiones con ciclo borrador → liberada → obsoleta | Historia intacta, una versión vigente por producto, cambios controlados | Hay que crear una versión nueva para cada cambio |

## Decisión

Versiones con ciclo de vida `draft` → `released` → `obsolete`:

- Solo un **borrador** puede editarse o borrarse. Cada producto tiene a lo sumo un borrador.
- **Liberar** exige al menos un paso, el producto activo y todas las estaciones de los pasos
  activas. Al liberar, la versión liberada anterior del mismo producto pasa a obsoleta: cada
  producto tiene una sola receta vigente, la que usarán las órdenes nuevas.
- **Nueva versión** copia los pasos y parámetros de la versión elegida en un borrador con el
  siguiente número.
- La secuencia de pasos es también la **ruta** de la pieza por la línea; no hay un catálogo de
  rutas aparte.
- El **interlock** se activa por paso (`requires_previous_ok`): la pieza solo inicia ese paso si
  pasó OK todos los anteriores.
- Los nombres de parámetro siguen las reglas de un nombre de variable (minúsculas, dígitos y guion
  bajo), porque serán las claves con que la estación reporte sus mediciones.
- Las reglas viven en `services/recipes.py`, no en las pantallas, para que valgan también desde
  la terminal o la API.

## Consecuencias

- Una orden siempre puede mostrar exactamente con qué pasos y límites se fabricó cada pieza.
- Para corregir una receta liberada hay dos clics: "Nueva versión" y luego "Liberar".
- Las versiones obsoletas se ocultan por omisión en la lista y se quitan con el reinicio de curso.
