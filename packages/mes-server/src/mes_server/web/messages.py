"""Spanish texts for the errors that services report.

Services raise errors with a stable ``code`` and, when it applies, the ``field`` involved. This
module turns them into the sentences users read, so the wording lives in one place.
"""

from mes_server.auth.passwords import MIN_PASSWORD_LENGTH
from mes_server.services.errors import ServiceError

FIELD_LABELS: dict[str, str] = {
    "code": "El código",
    "name": "El nombre",
    "description": "La descripción",
    "component_code": "El componente",
    "quantity": "La cantidad",
    "unit_of_measure": "La unidad",
    "username": "El usuario",
    "password": "La contraseña",
    "full_name": "El nombre completo",
    "role": "El rol",
    "password_confirm": "La confirmación",
    "confirmation": "La confirmación",
    "operation": "La operación",
    "station_id": "La estación",
    "product_id": "El producto",
}
"""How each input field is named at the start of a sentence."""

REFERENCE_LABELS: dict[str, tuple[str, str]] = {
    "recipes": ("receta", "recetas"),
    "work orders": ("orden de trabajo", "órdenes de trabajo"),
    "recipe steps": ("paso de receta", "pasos de receta"),
    "execution records": ("registro de ejecución", "registros de ejecución"),
    "downtime events": ("paro", "paros"),
}
"""Singular and plural Spanish names of the records that can reference a catalog entry."""

TABLE_LABELS: dict[str, str] = {
    "work_orders": "órdenes de trabajo",
    "units": "piezas",
    "execution_records": "registros de ejecución",
    "downtime_events": "paros",
    "recipe_steps": "pasos de receta",
    "recipes": "recetas",
    "bom_items": "componentes de listas de materiales",
    "products": "productos",
    "downtime_reasons": "motivos de paro",
    "users": "usuarios",
}
"""Spanish names of the tables a course reset empties."""

GENERIC_ERROR = "No se pudo completar la acción."


def _field(error: ServiceError) -> str:
    return FIELD_LABELS.get(error.field or "", "El valor")


def _agree(subject: str, masculine: str, feminine: str) -> str:
    """Pick the adjective form that agrees with the subject's article (El/La)."""
    return feminine if subject.startswith("La ") else masculine


def describe(error: ServiceError) -> str:
    """Return the Spanish sentence that explains a service error.

    Args:
        error: Error raised by a service.

    Returns:
        A sentence ready to show to the user.
    """
    field = _field(error)
    match error.code:
        case "blank":
            return f"{field} es {_agree(field, 'obligatorio', 'obligatoria')}."
        case "too_long":
            return f"{field} es demasiado {_agree(field, 'largo', 'larga')}."
        case "code_format":
            return f"{field} solo admite letras, números, punto, guion y guion bajo, sin espacios."
        case "already_exists" if error.field == "component_code":
            return "Ese componente ya está en la lista de materiales."
        case "already_exists" if error.field == "username":
            return "Ya existe un usuario con ese nombre."
        case "already_exists":
            return "Ya existe un registro con ese código."
        case "not_positive":
            return f"{field} debe ser mayor que cero."
        case "not_a_number" if error.field == "parameters":
            return "Los límites de los parámetros deben ser números."
        case "not_a_number":
            return f"{field} debe ser un número."
        case "not_found":
            return "El registro ya no existe. Recarga la página."
        case "in_use":
            return (
                "No se puede borrar porque tiene historia. "
                "Desactívalo o espera al reinicio de curso."
            )
        case "permission_denied":
            return "Tu rol no permite esta acción."
        case "username_format":
            return (
                "El usuario debe tener de 3 a 64 caracteres: minúsculas, números, "
                "punto, guion o guion bajo."
            )
        case "password_too_short":
            return f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres."
        case "password_mismatch":
            return "Las contraseñas no coinciden."
        case "self_action":
            return "No puedes hacer esto con tu propia cuenta."
        case "last_admin":
            return "Debe quedar al menos un administrador activo."
        case "confirmation":
            return "Escribe la palabra de confirmación exactamente como se indica."
        case "draft_exists":
            return (
                "Este producto ya tiene una versión en borrador. Termínala o bórrala antes de "
                "crear otra."
            )
        case "recipe_not_editable":
            return "Esta versión ya no se puede modificar. Crea una nueva versión."
        case "no_steps":
            return "La receta necesita al menos un paso para liberarse."
        case "inactive_product":
            return "El producto está inactivo."
        case "inactive_station" if error.field == "station_id":
            return "La estación está inactiva."
        case "inactive_station":
            return "La receta usa estaciones inactivas. Actívalas o cambia esos pasos."
        case "parameter_name":
            return (
                "Los nombres de parámetro deben empezar con letra y usar solo minúsculas, "
                "números y guion bajo (por ejemplo, torque_final)."
            )
        case "duplicate_parameter":
            return "Hay dos parámetros con el mismo nombre."
        case "invalid_limits":
            return "En un parámetro, el mínimo es mayor que el máximo."
        case "backup_failed":
            return "No se pudo crear el respaldo. No se borró ningún dato."
        case _:
            return GENERIC_ERROR


def describe_usage(usage: dict[str, int]) -> str:
    """Describe in Spanish which records reference a catalog entry.

    Args:
        usage: Counts keyed by reference label, as returned by the ``*_usage`` services.

    Returns:
        A phrase such as ``"2 recetas y 1 orden de trabajo"``.
    """
    parts = []
    for label, count in usage.items():
        singular, plural = REFERENCE_LABELS.get(label, (label, label))
        parts.append(f"{count} {singular if count == 1 else plural}")
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " y " + parts[-1]
