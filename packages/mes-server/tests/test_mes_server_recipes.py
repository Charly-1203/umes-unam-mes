import pytest

from mes_core.enums import RecipeStatus
from mes_server.services import products, recipes, stations
from mes_server.services.errors import NotFoundError, ValidationError


@pytest.fixture
def line(session):
    product = products.create_product(session, code="P-100", name="Ensamble")
    st10 = stations.create_station(session, code="ST-10", name="Carga")
    st20 = stations.create_station(session, code="ST-20", name="Atornillado")
    session.commit()
    return {"product": product.id, "st10": st10.id, "st20": st20.id}


def new_draft(session, line, name="Receta"):
    recipe = recipes.create_recipe(session, product_id=line["product"], name=name)
    session.commit()
    return recipe


def add(session, recipe, station, operation="OP", **extra):
    step = recipes.add_step(
        session, recipe.id, station_id=station, operation=operation, name=operation, **extra
    )
    session.commit()
    return step


def released(session, line):
    recipe = new_draft(session, line)
    add(session, recipe, line["st10"])
    recipes.release_recipe(session, recipe.id)
    session.commit()
    return recipe


# ---------------------------------------------------------------------------------------------
# Recipes
# ---------------------------------------------------------------------------------------------
def test_new_recipe_is_a_draft_with_version_one(session, line):
    recipe = new_draft(session, line)
    assert (recipe.version, recipe.status) == (1, RecipeStatus.DRAFT)


def test_recipe_for_missing_product_is_rejected(session):
    with pytest.raises(NotFoundError):
        recipes.create_recipe(session, product_id=999, name="X")


def test_recipe_for_inactive_product_is_rejected(session, line):
    products.set_product_active(session, line["product"], False)
    with pytest.raises(ValidationError) as exc:
        recipes.create_recipe(session, product_id=line["product"], name="X")
    assert exc.value.code == "inactive_product"


def test_only_one_draft_per_product(session, line):
    new_draft(session, line)
    with pytest.raises(ValidationError) as exc:
        recipes.create_recipe(session, product_id=line["product"], name="Otra")
    assert exc.value.code == "draft_exists"


def test_recipe_name_is_required(session, line):
    with pytest.raises(ValidationError) as exc:
        recipes.create_recipe(session, product_id=line["product"], name=" ")
    assert exc.value.field == "name"


def test_update_draft(session, line):
    recipe = new_draft(session, line)
    recipes.update_recipe(session, recipe.id, name="Nueva", description="Detalle")
    session.commit()
    assert (recipe.name, recipe.description) == ("Nueva", "Detalle")


def test_released_recipe_cannot_be_edited(session, line):
    recipe = released(session, line)
    with pytest.raises(ValidationError) as exc:
        recipes.update_recipe(session, recipe.id, name="X")
    assert exc.value.code == "recipe_not_editable"


def test_release_requires_steps(session, line):
    recipe = new_draft(session, line)
    with pytest.raises(ValidationError) as exc:
        recipes.release_recipe(session, recipe.id)
    assert exc.value.code == "no_steps"


def test_release_rejects_inactive_stations(session, line):
    recipe = new_draft(session, line)
    add(session, recipe, line["st10"])
    stations.set_station_active(session, line["st10"], False)
    with pytest.raises(ValidationError) as exc:
        recipes.release_recipe(session, recipe.id)
    assert exc.value.code == "inactive_station"
    assert "ST-10" in str(exc.value)


def test_release_rejects_inactive_product(session, line):
    recipe = new_draft(session, line)
    add(session, recipe, line["st10"])
    products.set_product_active(session, line["product"], False)
    with pytest.raises(ValidationError) as exc:
        recipes.release_recipe(session, recipe.id)
    assert exc.value.code == "inactive_product"


def test_release_records_the_time(session, line):
    recipe = released(session, line)
    assert recipe.status is RecipeStatus.RELEASED
    assert recipe.released_at is not None
    assert recipes.released_recipe(session, line["product"]).id == recipe.id


def test_new_version_copies_steps_into_a_draft(session, line):
    original = new_draft(session, line)
    add(session, original, line["st10"], "LOAD")
    add(
        session,
        original,
        line["st20"],
        "SCREW",
        parameters=[{"name": "torque", "minimum": 5, "maximum": 7}],
        requires_previous_ok=True,
    )
    recipes.release_recipe(session, original.id)
    copy = recipes.new_version(session, original.id)
    session.commit()
    assert (copy.version, copy.status) == (2, RecipeStatus.DRAFT)
    assert [(s.sequence, s.operation, s.requires_previous_ok) for s in copy.steps] == [
        (1, "LOAD", False),
        (2, "SCREW", True),
    ]
    assert copy.steps[1].parameters[0]["maximum"] == 7
    copy.steps[1].parameters[0]["maximum"] = 99
    assert original.steps[1].parameters[0]["maximum"] == 7, "the copy must not share data"


def test_releasing_a_new_version_makes_the_previous_one_obsolete(session, line):
    first = released(session, line)
    second = recipes.new_version(session, first.id)
    recipes.release_recipe(session, second.id)
    session.commit()
    assert first.status is RecipeStatus.OBSOLETE
    assert second.status is RecipeStatus.RELEASED
    assert recipes.released_recipe(session, line["product"]).version == 2


def test_new_version_is_refused_while_a_draft_exists(session, line):
    first = released(session, line)
    recipes.new_version(session, first.id)
    session.commit()
    with pytest.raises(ValidationError) as exc:
        recipes.new_version(session, first.id)
    assert exc.value.code == "draft_exists"


def test_list_hides_obsolete_versions_unless_requested(session, line):
    first = released(session, line)
    recipes.release_recipe(session, recipes.new_version(session, first.id).id)
    session.commit()
    assert [r.version for r in recipes.list_recipes(session)] == [2]
    assert [r.version for r in recipes.list_recipes(session, include_obsolete=True)] == [2, 1]


def test_list_filters_by_product(session, line):
    other = products.create_product(session, code="P-200", name="Otro")
    recipes.create_recipe(session, product_id=other.id, name="Otra")
    new_draft(session, line)
    session.commit()
    assert [r.product.code for r in recipes.list_recipes(session, product_id=other.id)] == ["P-200"]


def test_delete_draft(session, line):
    recipe = new_draft(session, line)
    add(session, recipe, line["st10"])
    recipes.delete_recipe(session, recipe.id)
    session.commit()
    assert recipes.list_recipes(session, include_obsolete=True) == []


def test_released_recipe_cannot_be_deleted(session, line):
    recipe = released(session, line)
    with pytest.raises(ValidationError):
        recipes.delete_recipe(session, recipe.id)


def test_route_lists_stations_without_consecutive_repeats(session, line):
    recipe = new_draft(session, line)
    for station in ("st10", "st20", "st20", "st10"):
        add(session, recipe, line[station])
    assert recipes.route(recipe) == ["ST-10", "ST-20", "ST-10"]


# ---------------------------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------------------------
def test_steps_are_numbered_in_order(session, line):
    recipe = new_draft(session, line)
    add(session, recipe, line["st10"], "load")
    add(session, recipe, line["st20"], "screw")
    assert [(s.sequence, s.operation) for s in recipe.steps] == [(1, "LOAD"), (2, "SCREW")]


def test_step_requires_an_active_station(session, line):
    recipe = new_draft(session, line)
    stations.set_station_active(session, line["st10"], False)
    with pytest.raises(ValidationError) as exc:
        add(session, recipe, line["st10"])
    assert (exc.value.code, exc.value.field) == ("inactive_station", "station_id")


def test_step_on_released_recipe_is_refused(session, line):
    recipe = released(session, line)
    with pytest.raises(ValidationError) as exc:
        add(session, recipe, line["st10"])
    assert exc.value.code == "recipe_not_editable"


def test_update_step(session, line):
    recipe = new_draft(session, line)
    step = add(session, recipe, line["st10"], "load")
    recipes.update_step(
        session,
        step.id,
        station_id=line["st20"],
        operation="screw",
        name="Atornillar",
        requires_previous_ok=True,
        parameters=[{"name": "torque", "minimum": "5", "maximum": "7.5", "unit": "N·m"}],
    )
    session.commit()
    assert (step.station_id, step.operation, step.name, step.requires_previous_ok) == (
        line["st20"],
        "SCREW",
        "Atornillar",
        True,
    )
    assert step.parameters == [
        {"name": "torque", "minimum": 5.0, "maximum": 7.5, "nominal": None, "unit": "N·m"}
    ]


def test_delete_step_renumbers_the_rest(session, line):
    recipe = new_draft(session, line)
    first = add(session, recipe, line["st10"], "A")
    add(session, recipe, line["st10"], "B")
    add(session, recipe, line["st10"], "C")
    recipes.delete_step(session, first.id)
    session.commit()
    assert [(s.sequence, s.operation) for s in recipe.steps] == [(1, "B"), (2, "C")]


def test_move_step_up_and_down(session, line):
    recipe = new_draft(session, line)
    add(session, recipe, line["st10"], "A")
    b = add(session, recipe, line["st10"], "B")
    add(session, recipe, line["st10"], "C")
    recipes.move_step(session, b.id, -1)
    assert [s.operation for s in recipe.steps] == ["B", "A", "C"]
    recipes.move_step(session, b.id, +1)
    recipes.move_step(session, b.id, +1)
    session.commit()
    assert [(s.sequence, s.operation) for s in recipe.steps] == [(1, "A"), (2, "C"), (3, "B")]


def test_moving_past_the_ends_changes_nothing(session, line):
    recipe = new_draft(session, line)
    a = add(session, recipe, line["st10"], "A")
    c = add(session, recipe, line["st10"], "C")
    recipes.move_step(session, a.id, -1)
    recipes.move_step(session, c.id, +1)
    assert [s.operation for s in recipe.steps] == ["A", "C"]


@pytest.mark.parametrize("action", ["update", "delete", "move"])
def test_steps_of_released_recipes_are_frozen(session, line, action):
    recipe = released(session, line)
    step = recipe.steps[0]
    with pytest.raises(ValidationError):
        if action == "update":
            recipes.update_step(session, step.id, station_id=line["st10"], operation="X", name="X")
        elif action == "delete":
            recipes.delete_step(session, step.id)
        else:
            recipes.move_step(session, step.id, 1)


# ---------------------------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------------------------
def test_parameters_are_normalized():
    clean = recipes.normalize_parameters(
        [
            {"name": " Torque ", "minimum": "5", "maximum": "7", "nominal": "", "unit": " N·m "},
            {"name": "", "minimum": "1"},
            {"name": "angle", "maximum": 90},
        ]
    )
    assert clean == [
        {"name": "torque", "minimum": 5.0, "maximum": 7.0, "nominal": None, "unit": "N·m"},
        {"name": "angle", "minimum": None, "maximum": 90.0, "nominal": None, "unit": None},
    ]


@pytest.mark.parametrize(
    ("rows", "code"),
    [
        ([{"name": "torque"}, {"name": "TORQUE"}], "duplicate_parameter"),
        ([{"name": "par con espacio"}], "parameter_name"),
        ([{"name": "1torque"}], "parameter_name"),
        ([{"name": "torque", "minimum": "abc"}], "not_a_number"),
        ([{"name": "torque", "minimum": 9, "maximum": 1}], "invalid_limits"),
    ],
)
def test_invalid_parameters_are_rejected(rows, code):
    with pytest.raises(ValidationError) as exc:
        recipes.normalize_parameters(rows)
    assert (exc.value.code, exc.value.field) == (code, "parameters")


def test_stored_parameters_become_limits(session, line):
    recipe = new_draft(session, line)
    step = add(
        session, recipe, line["st10"], parameters=[{"name": "torque", "minimum": 5, "maximum": 7}]
    )
    assert step.limits()[0].evaluate(6) == "ok"
    assert step.limits()[0].evaluate(8) == "nok"
