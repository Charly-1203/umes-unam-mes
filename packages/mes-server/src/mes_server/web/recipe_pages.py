"""Recipe screens: list of recipes and the editor of one recipe with its steps."""

from collections.abc import Callable
from typing import Any

from nicegui import ui
from sqlalchemy import Engine
from sqlmodel import Session

from mes_core.enums import RecipeStatus
from mes_server.db.engine import session_scope
from mes_server.db.models import Recipe, User
from mes_server.services import products, recipes, stations
from mes_server.services.errors import NotFoundError, ServiceError, ValidationError
from mes_server.web.components import (
    Column,
    Field,
    confirm_dialog,
    data_table,
    form_dialog,
    icon_button,
    info_dialog,
    page_header,
)
from mes_server.web.messages import describe

Row = dict[str, Any]

STATUS_LABELS = {
    RecipeStatus.DRAFT: ("Borrador", "mes-chip--draft"),
    RecipeStatus.RELEASED: ("Liberada", "mes-chip--active"),
    RecipeStatus.OBSOLETE: ("Obsoleta", "mes-chip--inactive"),
}

RECIPE_FIELDS = (
    Field("name", "Nombre"),
    Field("description", "Descripción", kind="textarea"),
)


def recipe_status_chip(status: RecipeStatus) -> None:
    """Show a recipe's lifecycle status.

    Args:
        status: Status to show.
    """
    label, css = STATUS_LABELS[RecipeStatus(status)]
    ui.label(label).classes(f"mes-chip {css}")


def format_limit(parameter: dict[str, Any]) -> str:
    """Describe a parameter and its acceptance range in one short phrase.

    Args:
        parameter: Stored definition with ``name``, ``minimum``, ``maximum`` and ``unit``.

    Returns:
        A phrase such as ``"torque 5–7 N·m"``, ``"angle ≥ 30"`` or ``"flag"``.
    """
    low, high = parameter.get("minimum"), parameter.get("maximum")
    unit = f" {parameter['unit']}" if parameter.get("unit") else ""
    if low is not None and high is not None:
        bounds = f" {low:g}–{high:g}{unit}"
    elif low is not None:
        bounds = f" ≥ {low:g}{unit}"
    elif high is not None:
        bounds = f" ≤ {high:g}{unit}"
    else:
        bounds = ""
    return f"{parameter['name']}{bounds}"


def recipe_title(recipe: Recipe) -> str:
    """Name a recipe as shown in titles: product code, version and name.

    Args:
        recipe: Recipe with its product loaded.

    Returns:
        A title such as ``"P-100 · v2 · Ensamble estándar"``.
    """
    return f"{recipe.product.code} · v{recipe.version} · {recipe.name}"


# ---------------------------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------------------------
def recipes_page(engine: Engine, user: User) -> None:
    """Build the list of recipes.

    Args:
        engine: Database engine.
        user: Signed-in user.
    """
    state = {"include_obsolete": False}

    def open_create() -> None:
        with Session(engine) as session:
            options = {p.id: f"{p.code} · {p.name}" for p in products.list_products(session)}
        if not options:
            info_dialog(
                "No hay productos activos",
                "Primero crea un producto en la sección Productos.",
            )
            return

        def save(values: dict[str, Any]) -> None:
            with session_scope(engine) as session:
                recipe = recipes.create_recipe(
                    session,
                    product_id=values["product_id"],
                    name=values["name"],
                    description=values["description"],
                )
                recipe_id = recipe.id
            ui.navigate.to(f"/recipes/{recipe_id}")

        form_dialog(
            "Nueva receta",
            (Field("product_id", "Producto", kind="select", options=options), *RECIPE_FIELDS),
            save,
            initial={"product_id": next(iter(options))},
            save_label="Crear",
        )

    def start_new_version(row: Row) -> None:
        try:
            with session_scope(engine) as session:
                draft_id = recipes.new_version(session, row["id"]).id
        except ServiceError as error:
            ui.notify(describe(error), type="negative")
            return
        ui.navigate.to(f"/recipes/{draft_id}")

    def start_delete(row: Row) -> None:
        def delete() -> None:
            with session_scope(engine) as session:
                recipes.delete_recipe(session, row["id"])
            table.refresh()
            ui.notify("Borrador eliminado.", type="positive")

        confirm_dialog(
            f"Borrar {row['product_code']} v{row['version']}",
            "Se borrará el borrador con todos sus pasos.",
            delete,
            confirm_label="Borrar",
            danger=True,
        )

    def row_actions(row: Row) -> None:
        key = f"{row['product_code']}-v{row['version']}"
        icon_button(
            "open_in_new",
            "Abrir",
            lambda: ui.navigate.to(f"/recipes/{row['id']}"),
            marker=f"open-{key}",
        )
        if row["status"] is RecipeStatus.DRAFT:
            icon_button(
                "delete", "Borrar", lambda: start_delete(row), marker=f"delete-{key}", danger=True
            )
        else:
            icon_button(
                "content_copy",
                "Nueva versión",
                lambda: start_new_version(row),
                marker=f"new-version-{key}",
            )

    with page_header("Recetas", "Pasos, parámetros y límites con que se fabrica cada producto."):
        ui.button("Nueva receta", icon="add", on_click=open_create).props(
            "unelevated no-caps"
        ).mark("recipe-new")

    with ui.element("div").classes("mes-panel"):
        with ui.element("div").classes("mes-toolbar"):
            ui.switch(
                "Mostrar obsoletas",
                on_change=lambda e: (state.update(include_obsolete=e.value), table.refresh()),
            ).mark("show-obsolete")

        @ui.refreshable
        def table() -> None:
            with Session(engine) as session:
                rows = [
                    {
                        "id": r.id,
                        "product_code": r.product.code,
                        "version": r.version,
                        "version_text": f"v{r.version}",
                        "name": r.name,
                        "steps": len(r.steps),
                        "status": r.status,
                    }
                    for r in recipes.list_recipes(
                        session, include_obsolete=state["include_obsolete"]
                    )
                ]
            data_table(
                (
                    Column(
                        "Producto",
                        "product_code",
                        render=lambda r: ui.label(r["product_code"]).classes("mes-cell-code"),
                    ),
                    Column("Versión", "version_text"),
                    Column("Nombre", "name"),
                    Column("Pasos", "steps", css="mes-cell-number"),
                    Column("Estado", "status", render=lambda r: recipe_status_chip(r["status"])),
                ),
                rows,
                actions=row_actions,
                empty_text="Aún no hay recetas. Crea la primera con «Nueva receta».",
            )

        table()


# ---------------------------------------------------------------------------------------------
# Step editor
# ---------------------------------------------------------------------------------------------
PARAMETER_HINT = (
    "Nombre en minúsculas, sin espacios (por ejemplo, torque_final). "
    "Los límites son opcionales e inclusivos."
)


def step_dialog(
    title: str,
    station_options: dict[int, str],
    on_save: Callable[[dict[str, Any]], None],
    *,
    initial: Row | None = None,
) -> ui.dialog:
    """Open the dialog that creates or edits a recipe step, including its parameters.

    Args:
        title: Dialog title.
        station_options: Active stations, by id.
        on_save: Receives the values; a :class:`ServiceError` keeps the dialog open and is
            shown under the input it refers to.
        initial: Values of the step being edited.

    Returns:
        The open dialog.
    """
    values = initial or {}
    parameters: list[dict[str, Any]] = [dict(p) for p in values.get("parameters", [])]

    with ui.dialog() as dialog, ui.card().classes("mes-dialog mes-dialog--wide"):
        ui.label(title).classes("mes-dialog-title")
        station = (
            ui.select(station_options, label="Estación", value=values.get("station_id"))
            .props("outlined")
            .classes("w-full")
            .mark("field-station_id")
        )
        operation = (
            ui.input("Operación", value=values.get("operation", ""))
            .props('outlined hint="Código que el gateway usa para pedir la operación al PLC."')
            .classes("w-full")
            .mark("field-operation")
        )
        name = (
            ui.input("Nombre", value=values.get("name", ""))
            .props('outlined hint="Lo que verá el operador."')
            .classes("w-full")
            .mark("field-name")
        )
        interlock = ui.checkbox(
            "Interlock: requiere que la pieza haya pasado OK todos los pasos anteriores",
            value=bool(values.get("requires_previous_ok")),
        ).mark("field-requires_previous_ok")

        with ui.row().classes("w-full items-center justify-between pt-2"):
            ui.label("Parámetros").classes("mes-panel-title")
            ui.button(
                "Agregar parámetro",
                icon="add",
                on_click=lambda: (
                    parameters.append({"name": "", "minimum": None, "maximum": None}),
                    parameter_rows.refresh(),
                ),
            ).props("flat no-caps dense").mark("parameter-add")
        ui.label(PARAMETER_HINT).classes("mes-dialog-text")
        parameter_error = ui.label("").classes("mes-field-error").mark("parameters-error")
        parameter_error.set_visibility(False)

        @ui.refreshable
        def parameter_rows() -> None:
            if not parameters:
                ui.label("Este paso no mide parámetros.").classes("mes-empty")
                return
            for index, parameter in enumerate(parameters):
                with ui.element("div").classes("mes-parameter-row"):
                    ui.input("Nombre").bind_value(parameter, "name").props("outlined dense").mark(
                        f"parameter-{index}-name"
                    )
                    for key, label in (
                        ("minimum", "Mín."),
                        ("maximum", "Máx."),
                        ("nominal", "Nom."),
                    ):
                        ui.number(label).bind_value(parameter, key).props("outlined dense").mark(
                            f"parameter-{index}-{key}"
                        )
                    ui.input("Unidad").bind_value(parameter, "unit").props("outlined dense").mark(
                        f"parameter-{index}-unit"
                    )
                    ui.button(
                        icon="close",
                        on_click=lambda i=index: (parameters.pop(i), parameter_rows.refresh()),
                    ).props('flat round dense color=negative aria-label="Quitar parámetro"').mark(
                        f"parameter-{index}-remove"
                    )

        parameter_rows()

        inputs = {"station_id": station, "operation": operation, "name": name}

        def save() -> None:
            for element in inputs.values():
                element.error = None
            parameter_error.set_visibility(False)
            data = {
                "station_id": station.value,
                "operation": operation.value or "",
                "name": name.value or "",
                "requires_previous_ok": interlock.value,
                "parameters": parameters,
            }
            try:
                if data["station_id"] is None:
                    raise ValidationError("Station is required.", code="blank", field="station_id")
                on_save(data)
            except ServiceError as error:
                message = describe(error)
                if error.field in inputs:
                    inputs[error.field].error = message
                elif error.field == "parameters":
                    parameter_error.text = message
                    parameter_error.set_visibility(True)
                else:
                    ui.notify(message, type="negative")
                return
            dialog.close()

        with ui.row().classes("w-full justify-end gap-2 pt-2"):
            ui.button("Cancelar", on_click=dialog.close).props("flat no-caps").mark("dialog-cancel")
            ui.button("Guardar", on_click=save).props("unelevated no-caps").mark("dialog-save")

    def dispose(event: Any) -> None:
        if not event.value:
            dialog.delete()

    dialog.on_value_change(dispose)
    dialog.open()
    return dialog


# ---------------------------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------------------------
def recipe_detail_page(engine: Engine, user: User, recipe_id: str) -> None:
    """Build the editor of one recipe.

    Args:
        engine: Database engine.
        user: Signed-in user.
        recipe_id: Recipe id taken from the URL.
    """
    try:
        rid = int(recipe_id)
        with Session(engine) as session:
            recipes.get_recipe(session, rid)
    except (ValueError, NotFoundError):
        with ui.element("div").classes("mes-panel"):
            ui.label("La receta no existe.").classes("mes-empty")
            ui.button("Volver a recetas", on_click=lambda: ui.navigate.to("/recipes")).props(
                "flat no-caps"
            )
        return

    def apply(action: Callable[[Session], Any], message: str) -> None:
        with session_scope(engine) as session:
            action(session)
        content.refresh()
        ui.notify(message, type="positive")

    def station_options() -> dict[int, str]:
        with Session(engine) as session:
            return {s.id: f"{s.code} · {s.name}" for s in stations.list_stations(session)}

    @ui.refreshable
    def content() -> None:
        with Session(engine) as session:
            recipe = recipes.get_recipe(session, rid)
            info = {
                "title": recipe_title(recipe),
                "description": recipe.description,
                "name": recipe.name,
                "status": recipe.status,
                "version": recipe.version,
                "product_id": recipe.product_id,
                "route": recipes.route(recipe),
            }
            current = recipes.released_recipe(session, recipe.product_id)
            current_version = current.version if current and current.id != rid else None
            steps = [
                {
                    "id": step.id,
                    "sequence": step.sequence,
                    "station_id": step.station_id,
                    "station": step.station.code,
                    "operation": step.operation,
                    "name": step.name,
                    "parameters": step.parameters,
                    "parameters_text": "; ".join(format_limit(p) for p in step.parameters),
                    "requires_previous_ok": step.requires_previous_ok,
                }
                for step in recipe.steps
            ]
        editable = info["status"] is RecipeStatus.DRAFT
        _detail_header(engine, rid, info, current_version, editable, apply)
        _route_panel(info["route"])
        _steps_panel(rid, steps, editable, station_options, apply)

    ui.button("Recetas", icon="arrow_back", on_click=lambda: ui.navigate.to("/recipes")).props(
        "flat no-caps dense"
    ).classes("self-start").mark("back-to-recipes")
    content()


def _detail_header(
    engine: Engine,
    rid: int,
    info: Row,
    current_version: int | None,
    editable: bool,
    apply: Callable[[Callable[[Session], Any], str], None],
) -> None:
    def edit() -> None:
        form_dialog(
            "Editar receta",
            RECIPE_FIELDS,
            lambda v: apply(
                lambda s: recipes.update_recipe(
                    s, rid, name=v["name"], description=v["description"]
                ),
                "Cambios guardados.",
            ),
            initial=info,
        )

    def release() -> None:
        message = f"La versión v{info['version']} quedará congelada y la usarán las órdenes nuevas."
        if current_version is not None:
            message += f" La versión v{current_version}, liberada hoy, pasará a obsoleta."
        confirm_dialog(
            f"Liberar v{info['version']}",
            message,
            lambda: apply(lambda s: recipes.release_recipe(s, rid), "Receta liberada."),
            confirm_label="Liberar",
        )

    def new_version() -> None:
        try:
            with session_scope(engine) as session:
                draft_id = recipes.new_version(session, rid).id
        except ServiceError as error:
            ui.notify(describe(error), type="negative")
            return
        ui.navigate.to(f"/recipes/{draft_id}")

    def delete() -> None:
        def run() -> None:
            with session_scope(engine) as session:
                recipes.delete_recipe(session, rid)
            ui.navigate.to("/recipes")

        confirm_dialog(
            "Borrar borrador",
            "Se borrará el borrador con todos sus pasos.",
            run,
            confirm_label="Borrar",
            danger=True,
        )

    with page_header(info["title"], info["description"]):
        recipe_status_chip(info["status"])
        if editable:
            ui.button("Editar", icon="edit", on_click=edit).props("flat no-caps").mark(
                "recipe-edit"
            )
            ui.button("Borrar", icon="delete", on_click=delete).props(
                "flat no-caps color=negative"
            ).mark("recipe-delete")
            ui.button("Liberar", icon="verified", on_click=release).props(
                "unelevated no-caps"
            ).mark("recipe-release")
        else:
            ui.button("Nueva versión", icon="content_copy", on_click=new_version).props(
                "unelevated no-caps"
            ).mark("recipe-new-version")

    if not editable:
        with ui.element("div").classes("mes-notice w-full"):
            state = "liberada" if info["status"] is RecipeStatus.RELEASED else "obsoleta"
            ui.label(
                f"Esta versión está {state} y no se puede modificar. Para hacer cambios, crea "
                "una nueva versión."
            )


def _route_panel(route: list[str]) -> None:
    with ui.element("div").classes("mes-panel"):
        ui.label("Ruta").classes("mes-panel-title")
        if not route:
            ui.label("La ruta aparecerá al agregar pasos.").classes("mes-empty")
            return
        with ui.row().classes("items-center gap-2"):
            for index, code in enumerate(route):
                if index:
                    ui.icon("arrow_forward", size="18px").classes("text-grey-6")
                ui.label(code).classes("mes-route-stop")


def _steps_panel(
    rid: int,
    steps: list[Row],
    editable: bool,
    station_options: Callable[[], dict[int, str]],
    apply: Callable[[Callable[[Session], Any], str], None],
) -> None:
    def step_values(data: dict[str, Any]) -> dict[str, Any]:
        return {
            "station_id": data["station_id"],
            "operation": data["operation"],
            "name": data["name"],
            "parameters": data["parameters"],
            "requires_previous_ok": data["requires_previous_ok"],
        }

    def open_add() -> None:
        options = station_options()
        if not options:
            info_dialog(
                "No hay estaciones activas", "Primero crea una estación en la sección Estaciones."
            )
            return
        step_dialog(
            "Agregar paso",
            options,
            lambda data: apply(
                lambda s: recipes.add_step(s, rid, **step_values(data)), "Paso agregado."
            ),
            initial={"station_id": next(iter(options))},
        )

    def open_edit(row: Row) -> None:
        step_dialog(
            f"Editar paso {row['sequence']}",
            station_options(),
            lambda data: apply(
                lambda s: recipes.update_step(s, row["id"], **step_values(data)),
                "Paso actualizado.",
            ),
            initial=row,
        )

    def remove(row: Row) -> None:
        confirm_dialog(
            f"Quitar paso {row['sequence']}",
            "Los pasos siguientes se recorrerán una posición.",
            lambda: apply(lambda s: recipes.delete_step(s, row["id"]), "Paso quitado."),
            confirm_label="Quitar",
            danger=True,
        )

    def actions(row: Row) -> None:
        seq = row["sequence"]
        icon_button(
            "arrow_upward",
            "Subir",
            lambda: apply(lambda s: recipes.move_step(s, row["id"], -1), "Orden actualizado."),
            marker=f"step-up-{seq}",
        )
        icon_button(
            "arrow_downward",
            "Bajar",
            lambda: apply(lambda s: recipes.move_step(s, row["id"], +1), "Orden actualizado."),
            marker=f"step-down-{seq}",
        )
        icon_button("edit", "Editar", lambda: open_edit(row), marker=f"step-edit-{seq}")
        icon_button(
            "delete", "Quitar", lambda: remove(row), marker=f"step-delete-{seq}", danger=True
        )

    def interlock_cell(row: Row) -> None:
        if row["requires_previous_ok"]:
            with ui.row().classes("items-center gap-1 no-wrap"):
                ui.icon("lock", size="16px", color="primary")
                ui.label("Sí")
        else:
            ui.label("—")

    with ui.element("div").classes("mes-panel"):
        with ui.element("div").classes("mes-toolbar"):
            ui.label("Pasos").classes("mes-panel-title")
            if editable:
                ui.button("Agregar paso", icon="add", on_click=open_add).props(
                    "unelevated no-caps"
                ).mark("step-add")
        data_table(
            (
                Column("#", "sequence", css="mes-cell-number"),
                Column(
                    "Estación",
                    "station",
                    render=lambda r: ui.label(r["station"]).classes("mes-cell-code"),
                ),
                Column("Operación", "operation"),
                Column("Nombre", "name"),
                Column("Parámetros", "parameters_text"),
                Column("Interlock", "requires_previous_ok", render=interlock_cell),
            ),
            steps,
            actions=actions if editable else None,
            empty_text="Esta receta aún no tiene pasos.",
        )
