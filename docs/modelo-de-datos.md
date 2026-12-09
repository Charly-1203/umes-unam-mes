# Modelo de datos

El modelo es genérico a propósito: describe **qué** se produce, **dónde**, **cómo** y **qué
ocurrió realmente**, sin suponer un proceso en particular. Cualquier línea de producción del
laboratorio se representa llenando estas mismas tablas con datos distintos.

El código está en `packages/mes-server/src/mes_server/db/models.py`; los estados y sus reglas,
en `packages/mes-core/src/mes_core`.

## Diagrama entidad-relación

```mermaid
erDiagram
    PRODUCT ||--o{ BOM_ITEM : "se compone de"
    PRODUCT ||--o{ RECIPE : "se fabrica con"
    RECIPE ||--|{ RECIPE_STEP : "tiene"
    STATION ||--o{ RECIPE_STEP : "ejecuta"
    PRODUCT ||--o{ WORK_ORDER : "se solicita en"
    RECIPE |o--o{ WORK_ORDER : "se usa en"
    WORK_ORDER ||--o{ UNIT : "produce"
    UNIT ||--o{ EXECUTION_RECORD : "acumula"
    RECIPE_STEP ||--o{ EXECUTION_RECORD : "se registra en"
    STATION ||--o{ EXECUTION_RECORD : "registra"
    USER |o--o{ EXECUTION_RECORD : "opera"
    STATION ||--o{ DOWNTIME_EVENT : "sufre"
    DOWNTIME_REASON |o--o{ DOWNTIME_EVENT : "explica"
    USER |o--o{ DOWNTIME_EVENT : "reporta"

    PRODUCT {
        string code UK
        string name
    }
    BOM_ITEM {
        string component_code
        float quantity
        string unit_of_measure
    }
    RECIPE {
        int version
        enum status
    }
    RECIPE_STEP {
        int sequence
        string operation
        json parameters
        bool requires_previous_ok
    }
    STATION {
        string code UK
        string name
    }
    WORK_ORDER {
        string order_number UK
        int quantity
        enum status
    }
    UNIT {
        string serial_number UK
        enum status
    }
    EXECUTION_RECORD {
        enum result
        json measured_values
        datetime started_at
        datetime finished_at
    }
    DOWNTIME_EVENT {
        datetime started_at
        datetime ended_at
    }
    DOWNTIME_REASON {
        string code UK
        string description
    }
    USER {
        string username UK
        enum role
    }
```

## Entidades

| Entidad | Tabla | Qué representa | Nivel ISA-95 |
|---|---|---|---|
| Usuario | `users` | Persona que inicia sesión, con su rol | Recursos de personal |
| Producto | `products` | Lo que se fabrica, identificado por el código del ERP | Definición de producto |
| Componente de BOM | `bom_items` | Componente y cantidad necesarios por unidad de producto | Definición de producto |
| Estación | `stations` | Lugar donde se ejecutan pasos; cada una tiene su gateway | Recursos de equipo |
| Receta | `recipes` | Versión de cómo se fabrica un producto | Definición de producto |
| Paso de receta | `recipe_steps` | Una operación en una estación, con parámetros y límites | Definición de producto |
| Orden de trabajo | `work_orders` | Solicitud de producir una cantidad de un producto | Programación de producción |
| Unidad | `units` | Pieza individual con número de serie | Rendimiento de producción |
| Registro de ejecución | `execution_records` | Resultado de un paso sobre una pieza | Rendimiento de producción |
| Motivo de paro | `downtime_reasons` | Catálogo de causas de paro | Recursos de equipo |
| Evento de paro | `downtime_events` | Periodo en que una estación no produjo | Rendimiento de producción |
| Entrada de bitácora | `audit_entries` | Acción administrativa: respaldo o reinicio de curso | — |

## Conceptos clave

### La receta también es la ruta

Cada paso indica en qué estación se ejecuta, así que el orden de los pasos define el recorrido
de la pieza por la línea. No existe una tabla de rutas separada; puede agregarse en el futuro si
se necesita que varias recetas compartan una ruta.

### Parámetros y límites

Cada paso guarda sus parámetros como una lista JSON:

```json
[
  {"name": "torque", "minimum": 5.0, "maximum": 7.0, "nominal": 6.0, "unit": "N·m"},
  {"name": "angle", "minimum": 30, "maximum": 60, "unit": "°"}
]
```

Los límites son inclusivos y opcionales. Un paso es OK solo si **todos** sus parámetros se
midieron y están dentro de rango. La regla vive en `mes_core.limits`, de modo que el servidor y
el gateway la aplican igual.

### Interlock

El campo `requires_previous_ok` de un paso activa el interlock: una pieza solo puede iniciar ese
paso si todos los pasos anteriores de la receta terminaron OK para ella.

### Versionado de recetas

Una receta nace en `draft`, se libera (`released`) cuando ya tiene pasos y queda congelada. Para
cambiarla se crea una nueva versión y la anterior pasa a `obsolete`. Las órdenes conservan la
versión con la que se produjeron, lo que mantiene la trazabilidad.

| Regla | Motivo |
|---|---|
| Solo un borrador puede editarse | Lo liberado ya pudo usarse en producción |
| Un producto tiene a lo sumo un borrador | Nadie edita dos versiones que compiten entre sí |
| Liberar una versión vuelve obsoleta a la liberada anterior | Cada producto tiene una sola receta vigente para órdenes nuevas |
| Para liberar: al menos un paso, producto activo y todas sus estaciones activas | No se libera una receta que no podría ejecutarse |
| Solo un borrador puede borrarse | Las versiones liberadas y obsoletas son historia; las quita el reinicio de curso |
| Una nueva versión copia los pasos de la que se elija | Cambiar un parámetro no obliga a recapturar la receta |

### Parámetros de un paso

Cada paso guarda una lista de parámetros en `recipe_steps.parameters` (JSON). Cada parámetro tiene
`name`, `minimum`, `maximum`, `nominal` y `unit`; todos salvo el nombre son opcionales y los
límites son inclusivos.

El nombre es también la clave con la que la estación reportará la medición, por eso sigue las
reglas de un nombre de variable: empieza con minúscula y solo usa minúsculas, dígitos y guion bajo,
hasta 32 caracteres (`torque`, `leak_rate`). No puede repetirse dentro del paso, y el mínimo no
puede ser mayor que el máximo.

La **operación** de un paso es un código en mayúsculas (`SCREW`, `TEST`) que el gateway enviará
al PLC para pedirle qué hacer.

### Trazabilidad

Cada ejecución de un paso sobre una pieza genera un `execution_record`, incluidos los intentos
repetidos. Los registros no se modifican. El historial de una pieza es la lista de sus registros
ordenada por hora de inicio.

### Catálogos: desactivar y borrar

Productos, estaciones y motivos de paro se **desactivan** cuando ya no se usan: dejan de
ofrecerse para trabajo nuevo pero conservan su historia. Solo el administrador puede **borrar**,
y solo los registros que nada referencia. La historia se limpia con el reinicio de curso. Ver
[ADR 0008](adr/0008-desactivar-y-borrar-catalogos.md).

| Catálogo | Lo referencian |
|---|---|
| Producto | Recetas y órdenes de trabajo |
| Estación | Pasos de receta, registros de ejecución y paros |
| Motivo de paro | Paros |

### Bitácora

`audit_entries` registra las acciones administrativas (respaldos y reinicios de curso). Guarda al
autor como texto, no como referencia a `users`, para que la entrada sobreviva aunque el usuario
se borre. Ningún reinicio la borra.

## Ciclos de vida

### Orden de trabajo

```mermaid
stateDiagram-v2
    [*] --> created
    created --> released
    created --> cancelled
    released --> in_progress
    released --> cancelled
    in_progress --> paused
    paused --> in_progress
    paused --> cancelled
    in_progress --> completed
    completed --> closed
    closed --> [*]
    cancelled --> [*]
```

### Unidad

```mermaid
stateDiagram-v2
    [*] --> created
    created --> in_process
    created --> scrapped
    in_process --> passed
    in_process --> failed
    in_process --> scrapped
    failed --> in_process: retrabajo
    failed --> scrapped
    passed --> [*]
    scrapped --> [*]
```

### Receta

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> released: requiere al menos un paso
    released --> obsolete
    obsolete --> [*]
```

## Convenciones

- **Fechas y horas en UTC.** Las pantallas las convierten a hora local al mostrarlas.
- **Enumeraciones guardadas por su valor** (`"operator"`, no `"OPERATOR"`), igual que en los
  mensajes JSON.
- **Nombres de restricciones deterministas** (`uq_`, `ck_`, `fk_`, `ix_`, `pk_`) para que las
  migraciones funcionen igual en SQLite y PostgreSQL.
- **Claves foráneas siempre activas**, también en SQLite.
