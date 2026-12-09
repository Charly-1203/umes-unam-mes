"""Recipes: how each product is made, step by step and station by station.

Rules:

* A recipe belongs to one product and has a version number, unique per product.
* Only a **draft** can be edited. Releasing it freezes it; to change a released recipe, a new
  version is created as a copy, edited and released.
* Releasing a version makes the previously released version of the same product obsolete, so
  each product has at most one released recipe: the one new work orders use.
* A product has at most one draft at a time, so nobody edits two competing versions.
* Steps run in ``sequence`` order and each one names its station: the order of the steps is
  also the route of the unit through the line.
* Only drafts can be deleted. Released and obsolete versions are history; the course reset
  removes them.
"""

import re
from typing import Any

from sqlmodel import Session, func, select

from mes_core.enums import RecipeStatus
from mes_core.limits import ParameterLimit
from mes_server.db.models import Product, Recipe, RecipeStep, Station
from mes_server.services import catalog
from mes_server.services.errors import ValidationError
from mes_server.services.validation import normalize_code, optional_text, required_text

PARAMETER_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
"""Lowercase letter first, then lowercase letters, digits or underscores; at most 32 characters.

Parameter names are also the keys the station reports its measurements with, so they follow
the same rules as a variable name in most PLC and programming languages.
"""


# ---------------------------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------------------------
def list_recipes(
    session: Session, *, product_id: int | None = None, include_obsolete: bool = False
) -> list[Recipe]:
    """Return recipes ordered by product code and newest version first.

    Args:
        session: Open database session.
        product_id: Only the recipes of this product.
        include_obsolete: Also return obsolete versions.

    Returns:
        The recipes.
    """
    statement = (
        select(Recipe).join(Product).order_by(Product.code, Recipe.version.desc())  # type: ignore[attr-defined]
    )
    if product_id is not None:
        statement = statement.where(Recipe.product_id == product_id)
    if not include_obsolete:
        statement = statement.where(Recipe.status != RecipeStatus.OBSOLETE)
    return list(session.exec(statement).all())


def get_recipe(session: Session, recipe_id: int) -> Recipe:
    """Load a recipe.

    Args:
        session: Open database session.
        recipe_id: Primary key.

    Returns:
        The recipe.

    Raises:
        NotFoundError: If it does not exist.
    """
    return catalog.get_or_raise(session, Recipe, recipe_id)


def released_recipe(session: Session, product_id: int) -> Recipe | None:
    """Return the released recipe of a product, the one new work orders use.

    Args:
        session: Open database session.
        product_id: Product to look up.

    Returns:
        The released recipe, or ``None`` if the product has none.
    """
    statement = select(Recipe).where(
        Recipe.product_id == product_id, Recipe.status == RecipeStatus.RELEASED
    )
    return session.exec(statement).first()


def route(recipe: Recipe) -> list[str]:
    """Return the station codes a unit visits, in order, without consecutive repeats.

    Args:
        recipe: Recipe with its steps loaded.

    Returns:
        Station codes, such as ``["ST-10", "ST-20", "ST-30"]``.
    """
    stations: list[str] = []
    for step in recipe.steps:
        code = step.station.code
        if not stations or stations[-1] != code:
            stations.append(code)
    return stations


# ---------------------------------------------------------------------------------------------
# Recipes
# ---------------------------------------------------------------------------------------------
def _next_version(session: Session, product_id: int) -> int:
    highest = session.exec(
        select(func.max(Recipe.version)).where(Recipe.product_id == product_id)
    ).one()
    return (highest or 0) + 1


def _ensure_no_draft(session: Session, product_id: int) -> None:
    statement = select(Recipe).where(
        Recipe.product_id == product_id, Recipe.status == RecipeStatus.DRAFT
    )
    draft = session.exec(statement).first()
    if draft is not None:
        raise ValidationError(
            f"Product already has a draft recipe (version {draft.version}).", code="draft_exists"
        )


def _ensure_draft(recipe: Recipe) -> None:
    if recipe.status is not RecipeStatus.DRAFT:
        raise ValidationError(
            f"Recipe {recipe.id} is {recipe.status} and cannot be changed.",
            code="recipe_not_editable",
        )


def create_recipe(
    session: Session, *, product_id: int, name: str, description: str | None = None
) -> Recipe:
    """Create an empty draft recipe for a product, with the next version number.

    Args:
        session: Open database session. The caller commits.
        product_id: Product the recipe makes.
        name: Human-readable name.
        description: Optional free text.

    Returns:
        The new draft.

    Raises:
        NotFoundError: If the product does not exist.
        ValidationError: If the product is inactive, already has a draft, or a field is
            invalid.
    """
    product = catalog.get_or_raise(session, Product, product_id)
    if not product.is_active:
        raise ValidationError(
            f"Product {product.code} is inactive.", code="inactive_product", field="product_id"
        )
    _ensure_no_draft(session, product_id)
    recipe = Recipe(
        product_id=product_id,
        version=_next_version(session, product_id),
        name=required_text(name, field="name", max_length=128),
        description=optional_text(description, field="description", max_length=512),
    )
    session.add(recipe)
    session.flush()
    return recipe


def update_recipe(
    session: Session, recipe_id: int, *, name: str, description: str | None = None
) -> Recipe:
    """Change a draft's name and description.

    Args:
        session: Open database session. The caller commits.
        recipe_id: Primary key.
        name: New name.
        description: New description.

    Returns:
        The updated recipe.

    Raises:
        NotFoundError: If it does not exist.
        ValidationError: If it is not a draft or a field is invalid.
    """
    recipe = get_recipe(session, recipe_id)
    _ensure_draft(recipe)
    recipe.name = required_text(name, field="name", max_length=128)
    recipe.description = optional_text(description, field="description", max_length=512)
    session.add(recipe)
    return recipe


def new_version(session: Session, recipe_id: int) -> Recipe:
    """Create a draft that copies a recipe and its steps, with the next version number.

    Args:
        session: Open database session. The caller commits.
        recipe_id: Recipe to copy, in any status.

    Returns:
        The new draft.

    Raises:
        NotFoundError: If the recipe does not exist.
        ValidationError: If the product already has a draft or is inactive.
    """
    source = get_recipe(session, recipe_id)
    draft = create_recipe(
        session, product_id=source.product_id, name=source.name, description=source.description
    )
    for step in source.steps:
        draft.steps.append(
            RecipeStep(
                sequence=step.sequence,
                station_id=step.station_id,
                operation=step.operation,
                name=step.name,
                parameters=[dict(parameter) for parameter in step.parameters],
                requires_previous_ok=step.requires_previous_ok,
            )
        )
    session.add(draft)
    session.flush()
    return draft


def release_recipe(session: Session, recipe_id: int) -> Recipe:
    """Release a draft so work orders can use it; the previous release becomes obsolete.

    Args:
        session: Open database session. The caller commits.
        recipe_id: Draft to release.

    Returns:
        The released recipe.

    Raises:
        NotFoundError: If the recipe does not exist.
        ValidationError: If it is not a draft, has no steps, its product is inactive, or one
            of its stations is inactive.
    """
    recipe = get_recipe(session, recipe_id)
    _ensure_draft(recipe)
    if not recipe.steps:
        raise ValidationError(f"Recipe {recipe_id} has no steps.", code="no_steps")
    if not recipe.product.is_active:
        raise ValidationError(
            f"Product {recipe.product.code} is inactive.", code="inactive_product"
        )
    inactive = sorted({step.station.code for step in recipe.steps if not step.station.is_active})
    if inactive:
        raise ValidationError(
            f"Stations {', '.join(inactive)} are inactive.", code="inactive_station"
        )

    previous = released_recipe(session, recipe.product_id)
    if previous is not None:
        previous.change_status(RecipeStatus.OBSOLETE)
        session.add(previous)
    recipe.change_status(RecipeStatus.RELEASED)
    session.add(recipe)
    session.flush()
    return recipe


def delete_recipe(session: Session, recipe_id: int) -> None:
    """Delete a draft and its steps.

    Args:
        session: Open database session. The caller commits.
        recipe_id: Draft to delete.

    Raises:
        NotFoundError: If the recipe does not exist.
        ValidationError: If it is not a draft.
    """
    recipe = get_recipe(session, recipe_id)
    _ensure_draft(recipe)
    session.delete(recipe)
    session.flush()


# ---------------------------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------------------------
def _number(value: Any) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValidationError(
            f"'{value}' is not a number.", code="not_a_number", field="parameters"
        ) from None


def normalize_parameters(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize a step's parameter definitions.

    Rows whose name is blank are ignored, so an empty row left in a form does no harm.

    Args:
        raw: Rows with the keys ``name``, ``minimum``, ``maximum``, ``nominal`` and ``unit``;
            numbers may come as text.

    Returns:
        Clean definitions, ready to store.

    Raises:
        ValidationError: If a name is malformed or repeated, a value is not a number, or a
            minimum is greater than its maximum.
    """
    clean: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in raw:
        name = str(row.get("name") or "").strip().lower()
        if not name:
            continue
        if not PARAMETER_NAME_PATTERN.match(name):
            raise ValidationError(
                f"Invalid parameter name '{name}'.", code="parameter_name", field="parameters"
            )
        if name in seen:
            raise ValidationError(
                f"Parameter '{name}' is repeated.", code="duplicate_parameter", field="parameters"
            )
        seen.add(name)
        definition = {
            "name": name,
            "minimum": _number(row.get("minimum")),
            "maximum": _number(row.get("maximum")),
            "nominal": _number(row.get("nominal")),
            "unit": (str(row.get("unit") or "").strip() or None),
        }
        try:
            ParameterLimit(**definition)
        except ValueError:
            raise ValidationError(
                f"Parameter '{name}': minimum is greater than maximum.",
                code="invalid_limits",
                field="parameters",
            ) from None
        clean.append(definition)
    return clean


def _active_station(session: Session, station_id: int) -> Station:
    station = catalog.get_or_raise(session, Station, station_id)
    if not station.is_active:
        raise ValidationError(
            f"Station {station.code} is inactive.", code="inactive_station", field="station_id"
        )
    return station


def get_step(session: Session, step_id: int) -> RecipeStep:
    """Load a recipe step.

    Args:
        session: Open database session.
        step_id: Primary key.

    Returns:
        The step.

    Raises:
        NotFoundError: If it does not exist.
    """
    return catalog.get_or_raise(session, RecipeStep, step_id)


def add_step(
    session: Session,
    recipe_id: int,
    *,
    station_id: int,
    operation: str,
    name: str,
    parameters: list[dict[str, Any]] | None = None,
    requires_previous_ok: bool = False,
) -> RecipeStep:
    """Append a step at the end of a draft.

    Args:
        session: Open database session. The caller commits.
        recipe_id: Draft to change.
        station_id: Station that executes the step; it must be active.
        operation: Operation code the station performs, normalized to uppercase.
        name: Text shown to the operator.
        parameters: Parameter definitions with their limits.
        requires_previous_ok: Interlock: the unit must have passed every previous step.

    Returns:
        The new step.

    Raises:
        NotFoundError: If the recipe or station does not exist.
        ValidationError: If the recipe is not a draft, the station is inactive or a field is
            invalid.
    """
    recipe = get_recipe(session, recipe_id)
    _ensure_draft(recipe)
    _active_station(session, station_id)
    step = RecipeStep(
        recipe_id=recipe_id,
        sequence=len(recipe.steps) + 1,
        station_id=station_id,
        operation=normalize_code(operation, field="operation", max_length=64),
        name=required_text(name, field="name", max_length=128),
        parameters=normalize_parameters(parameters or []),
        requires_previous_ok=bool(requires_previous_ok),
    )
    session.add(step)
    session.flush()
    session.refresh(recipe)
    return step


def update_step(
    session: Session,
    step_id: int,
    *,
    station_id: int,
    operation: str,
    name: str,
    parameters: list[dict[str, Any]] | None = None,
    requires_previous_ok: bool = False,
) -> RecipeStep:
    """Change a step of a draft. Its position does not change.

    Args:
        session: Open database session. The caller commits.
        step_id: Step to change.
        station_id: Station that executes the step; it must be active.
        operation: Operation code, normalized to uppercase.
        name: Text shown to the operator.
        parameters: Parameter definitions with their limits.
        requires_previous_ok: Interlock flag.

    Returns:
        The updated step.

    Raises:
        NotFoundError: If the step or station does not exist.
        ValidationError: If the recipe is not a draft, the station is inactive or a field is
            invalid.
    """
    step = get_step(session, step_id)
    _ensure_draft(step.recipe)
    _active_station(session, station_id)
    step.station_id = station_id
    step.operation = normalize_code(operation, field="operation", max_length=64)
    step.name = required_text(name, field="name", max_length=128)
    step.parameters = normalize_parameters(parameters or [])
    step.requires_previous_ok = bool(requires_previous_ok)
    session.add(step)
    session.flush()
    return step


def _renumber(session: Session, steps: list[RecipeStep]) -> None:
    """Give ``steps`` the sequences 1..n in list order without breaking uniqueness."""
    offset = len(steps) + 1000
    for index, step in enumerate(steps):
        step.sequence = offset + index
        session.add(step)
    session.flush()
    for index, step in enumerate(steps, start=1):
        step.sequence = index
        session.add(step)
    session.flush()


def delete_step(session: Session, step_id: int) -> None:
    """Remove a step from a draft and close the gap in the numbering.

    Args:
        session: Open database session. The caller commits.
        step_id: Step to remove.

    Raises:
        NotFoundError: If the step does not exist.
        ValidationError: If the recipe is not a draft.
    """
    step = get_step(session, step_id)
    recipe = step.recipe
    _ensure_draft(recipe)
    remaining = [other for other in recipe.steps if other.id != step_id]
    recipe.steps.remove(step)
    session.delete(step)
    session.flush()
    _renumber(session, remaining)
    session.refresh(recipe)


def move_step(session: Session, step_id: int, offset: int) -> RecipeStep:
    """Move a step of a draft up (``-1``) or down (``+1``).

    Moving the first step up or the last one down leaves the recipe unchanged.

    Args:
        session: Open database session. The caller commits.
        step_id: Step to move.
        offset: ``-1`` to move it earlier, ``+1`` to move it later.

    Returns:
        The moved step.

    Raises:
        NotFoundError: If the step does not exist.
        ValidationError: If the recipe is not a draft.
    """
    step = get_step(session, step_id)
    recipe = step.recipe
    _ensure_draft(recipe)
    steps = list(recipe.steps)
    index = steps.index(step)
    target = index + offset
    if 0 <= target < len(steps):
        steps[index], steps[target] = steps[target], steps[index]
        _renumber(session, steps)
        session.refresh(recipe)
    return step
