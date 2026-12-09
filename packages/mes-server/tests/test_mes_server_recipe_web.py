import pytest
from nicegui.testing import user_simulation
from sqlmodel import Session

from mes_core.enums import RecipeStatus, Role
from mes_server.services import products, recipes, stations
from mes_server.services.users import create_user
from mes_server.web.app import build_root
from mes_server.web.recipe_pages import format_limit

PASSWORD = "secret123"


@pytest.fixture
async def visitor(engine):
    async with user_simulation(root=build_root(engine)) as user:
        yield user


@pytest.fixture
def line(engine):
    with Session(engine) as session:
        product = products.create_product(session, code="P-100", name="Ensamble")
        st10 = stations.create_station(session, code="ST-10", name="Carga")
        st20 = stations.create_station(session, code="ST-20", name="Atornillado")
        session.commit()
        return {"product": product.id, "st10": st10.id, "st20": st20.id}


async def sign_in_as(engine, visitor, role, username="tester"):
    with Session(engine) as session:
        create_user(session, username=username, full_name="Tester", password=PASSWORD, role=role)
        session.commit()
    await visitor.open("/")
    visitor.find("Usuario").type(username)
    visitor.find("Contraseña").type(PASSWORD)
    visitor.find("Entrar").click()
    await visitor.should_see("Hola,")


def set_value(visitor, marker, value):
    visitor.find(marker=marker).elements.pop().value = value


def seed_recipe(engine, line, steps=(("st10", "LOAD"),), release=False):
    with Session(engine) as session:
        recipe = recipes.create_recipe(session, product_id=line["product"], name="Estándar")
        for station, operation in steps:
            recipes.add_step(
                session, recipe.id, station_id=line[station], operation=operation, name=operation
            )
        if release:
            recipes.release_recipe(session, recipe.id)
        session.commit()
        return recipe.id


def load(engine, recipe_id):
    with Session(engine) as session:
        recipe = recipes.get_recipe(session, recipe_id)
        return recipe.status, [(s.sequence, s.operation) for s in recipe.steps]


# ---------------------------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------------------------
async def test_empty_list(engine, visitor):
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open("/recipes")
    await visitor.should_see("Aún no hay recetas.")


async def test_new_recipe_needs_an_active_product(engine, visitor):
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open("/recipes")
    visitor.find(marker="recipe-new").click()
    await visitor.should_see("No hay productos activos")


async def test_create_recipe_opens_its_editor(engine, visitor, line):
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open("/recipes")
    visitor.find(marker="recipe-new").click()
    visitor.find(marker="field-name").type("Estándar")
    visitor.find(marker="dialog-save").click()
    await visitor.should_see("P-100 · v1 · Estándar")
    await visitor.should_see("Borrador")
    await visitor.should_see("Esta receta aún no tiene pasos.")


async def test_list_shows_recipes_and_hides_obsolete(engine, visitor, line):
    first = seed_recipe(engine, line, release=True)
    with Session(engine) as session:
        recipes.release_recipe(session, recipes.new_version(session, first).id)
        session.commit()
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open("/recipes")
    await visitor.should_see(marker="open-P-100-v2")
    await visitor.should_not_see(marker="open-P-100-v1")
    visitor.find(marker="show-obsolete").click()
    await visitor.should_see(marker="open-P-100-v1")
    await visitor.should_see("Obsoleta")


async def test_delete_draft_from_the_list(engine, visitor, line):
    seed_recipe(engine, line)
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open("/recipes")
    visitor.find(marker="delete-P-100-v1").click()
    visitor.find(marker="dialog-confirm").click()
    await visitor.should_see("Borrador eliminado.")
    await visitor.should_see("Aún no hay recetas.")


# ---------------------------------------------------------------------------------------------
# Editor
# ---------------------------------------------------------------------------------------------
async def test_add_a_step_with_parameters_and_interlock(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=())
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="step-add").click()
    set_value(visitor, "field-station_id", line["st20"])
    visitor.find(marker="field-operation").type("screw")
    visitor.find(marker="field-name").type("Atornillar tapa")
    set_value(visitor, "field-requires_previous_ok", True)
    visitor.find(marker="parameter-add").click()
    await visitor.should_see(marker="parameter-0-name")
    visitor.find(marker="parameter-0-name").type("torque")
    set_value(visitor, "parameter-0-minimum", 5)
    set_value(visitor, "parameter-0-maximum", 7)
    visitor.find(marker="parameter-0-unit").type("N·m")
    visitor.find(marker="dialog-save").click()
    await visitor.should_see("Paso agregado.")
    await visitor.should_see("torque 5–7 N·m")
    await visitor.should_see("Sí")
    with Session(engine) as session:
        step = recipes.get_recipe(session, recipe_id).steps[0]
        assert (step.operation, step.requires_previous_ok) == ("SCREW", True)
        assert step.parameters[0]["unit"] == "N·m"


async def test_invalid_limits_are_shown_in_the_step_dialog(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=())
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="step-add").click()
    visitor.find(marker="field-operation").type("screw")
    visitor.find(marker="field-name").type("Atornillar")
    visitor.find(marker="parameter-add").click()
    await visitor.should_see(marker="parameter-0-name")
    visitor.find(marker="parameter-0-name").type("torque")
    set_value(visitor, "parameter-0-minimum", 9)
    set_value(visitor, "parameter-0-maximum", 1)
    visitor.find(marker="dialog-save").click()
    error = visitor.find(marker="parameters-error").elements.pop()
    assert error.text == "En un parámetro, el mínimo es mayor que el máximo."
    assert error.visible


async def test_blank_operation_is_reported_under_the_field(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=())
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="step-add").click()
    visitor.find(marker="field-name").type("Paso")
    visitor.find(marker="dialog-save").click()
    assert visitor.find(marker="field-operation").elements.pop().error == (
        "La operación es obligatoria."
    )


async def test_route_follows_the_steps(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=(("st10", "LOAD"), ("st20", "SCREW")))
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    await visitor.should_see("Ruta")
    await visitor.should_see("ST-10")
    await visitor.should_see("ST-20")


async def test_move_and_remove_steps(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=(("st10", "A"), ("st10", "B"), ("st10", "C")))
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="step-down-1").click()
    await visitor.should_see("Orden actualizado.")
    assert load(engine, recipe_id)[1] == [(1, "B"), (2, "A"), (3, "C")]
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="step-delete-1").click()
    visitor.find(marker="dialog-confirm").click()
    await visitor.should_see("Paso quitado.")
    assert load(engine, recipe_id)[1] == [(1, "A"), (2, "C")]
    await visitor.should_see(marker="step-up-2")


async def test_release_freezes_the_recipe(engine, visitor, line):
    recipe_id = seed_recipe(engine, line)
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="recipe-release").click()
    visitor.find(marker="dialog-confirm").click()
    await visitor.should_see("Receta liberada.")
    await visitor.should_see("Esta versión está liberada")
    await visitor.should_not_see(marker="step-add")
    await visitor.should_not_see(marker="step-edit-1")
    assert load(engine, recipe_id)[0] is RecipeStatus.RELEASED


async def test_release_without_steps_is_explained(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=())
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="recipe-release").click()
    visitor.find(marker="dialog-confirm").click()
    await visitor.should_see("La receta necesita al menos un paso para liberarse.")


async def test_new_version_opens_a_copy(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, steps=(("st10", "LOAD"), ("st20", "SCREW")), release=True)
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="recipe-new-version").click()
    await visitor.should_see("P-100 · v2 · Estándar")
    await visitor.should_see(marker="step-edit-2")


async def test_second_draft_is_refused(engine, visitor, line):
    recipe_id = seed_recipe(engine, line, release=True)
    with Session(engine) as session:
        recipes.new_version(session, recipe_id)
        session.commit()
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="recipe-new-version").click()
    await visitor.should_see("Este producto ya tiene una versión en borrador.")


async def test_edit_recipe_data(engine, visitor, line):
    recipe_id = seed_recipe(engine, line)
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open(f"/recipes/{recipe_id}")
    visitor.find(marker="recipe-edit").click()
    visitor.find(marker="field-name").clear().type("Ensamble rápido")
    visitor.find(marker="dialog-save").click()
    await visitor.should_see("P-100 · v1 · Ensamble rápido")


async def test_unknown_recipe(engine, visitor):
    await sign_in_as(engine, visitor, Role.PROCESS_ENGINEER)
    await visitor.open("/recipes/999")
    await visitor.should_see("La receta no existe.")


async def test_operator_cannot_open_recipes(engine, visitor, line):
    recipe_id = seed_recipe(engine, line)
    await sign_in_as(engine, visitor, Role.OPERATOR)
    await visitor.open(f"/recipes/{recipe_id}")
    await visitor.should_see("No tienes permiso para abrir esta sección.")


# ---------------------------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("parameter", "text"),
    [
        ({"name": "torque", "minimum": 5.0, "maximum": 7.0, "unit": "N·m"}, "torque 5–7 N·m"),
        ({"name": "angle", "minimum": 30.0, "maximum": None, "unit": None}, "angle ≥ 30"),
        ({"name": "leak", "minimum": None, "maximum": 0.5, "unit": "mbar"}, "leak ≤ 0.5 mbar"),
        ({"name": "flag", "minimum": None, "maximum": None, "unit": None}, "flag"),
    ],
)
def test_format_limit(parameter, text):
    assert format_limit(parameter) == text
