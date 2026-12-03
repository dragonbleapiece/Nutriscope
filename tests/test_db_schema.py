"""Schéma de la base (``nutriscope.db``) : contraintes issues de ``schema.py``, et migrations Alembic.

1. Les contraintes CHECK sont construites à partir des constantes métier de ``nutriscope.schema`` :
   la base refuse ce que le nettoyage refuse. Vérifié sur SQLite (tables créées par les modèles).
2. Les migrations Alembic produisent exactement le schéma des modèles, CHECK comprises (qu'Alembic
   ne compare pas), et se défont proprement. Il faut un vrai PostgreSQL (extension pg_trgm, expressions régulières) : le test crée une base
   temporaire, puis la supprime. Sauté si aucun serveur n'est joignable.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from nutriscope.db.models import Base, Nutrition, Product, Score, sql_number
from nutriscope.schema import KJ_MAX, NUTRIENT_BOUNDS, PNNS_GROUPS

CODE = "3017620422003"


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Product(code=CODE, name="Nutella", pnns_group_1=PNNS_GROUPS[0]))
        session.commit()
        yield session
    engine.dispose()


def constraint_sql(table, name: str) -> str:
    return next(str(constraint.sqltext) for constraint in table.constraints if constraint.name == name)


def test_bounds_come_from_the_business_constants():
    assert constraint_sql(Nutrition.__table__, "chk_energy") == f"energy_100g BETWEEN 0 AND {sql_number(KJ_MAX)}"
    low, high = NUTRIENT_BOUNDS["sodium_100g"]
    assert constraint_sql(Nutrition.__table__, "chk_sodium") == f"sodium_100g BETWEEN {low:g} AND {high:g}"
    assert "'Baby foods'" in constraint_sql(Product.__table__, "chk_product_pnns_group_1")


def test_ddl_numbers_are_rounded_to_the_column_scale():
    assert sql_number(900 * 4.184) == "3765.6"        # et non 3765.6000000000004
    assert sql_number(100.0) == "100"
    assert sql_number(0.5) == "0.5"


@pytest.mark.parametrize("values", [
    {"fat_100g": 100.5},                                     # au-delà de 100 g
    {"sodium_100g": 40.5},                                   # sel = sodium × 2,5 ≤ 100 g
    {"energy_kcal_100g": 901},
    {"sugars_100g": 10, "carbohydrates_100g": 9},            # sucres > glucides + 0,5
    {"saturated_fat_100g": 5.6, "fat_100g": 5},
])
def test_database_refuses_out_of_bounds_nutrients(session, values):
    session.add(Nutrition(product_code=CODE, **values))
    with pytest.raises(IntegrityError):
        session.flush()


def test_database_accepts_values_within_bounds(session):
    session.add(Nutrition(product_code=CODE, fat_100g=100, sugars_100g=10, carbohydrates_100g=9.6, sodium_100g=40))
    session.add(Score(product_code=CODE, nutriscore_grade="not-applicable", environmental_score_grade="a-plus"))
    session.flush()


@pytest.mark.parametrize("model, values", [
    (Score, {"product_code": CODE, "nutriscore_grade": "f"}),
    (Score, {"product_code": CODE, "environmental_score_grade": "g"}),
    (Product, {"code": "20000001", "pnns_group_1": "Snacks"}),
])
def test_database_refuses_unknown_values(session, model, values):
    session.add(model(**values))
    with pytest.raises(IntegrityError):
        session.flush()


# --- Migrations, sur PostgreSQL ---------------------------------------------------------------------

REFERENCE_SCHEMA = "models_ref"


@pytest.fixture(scope="module")
def migrated_engine():
    """Une base PostgreSQL temporaire, mise à jour par les migrations (``upgrade head``), supprimée à la fin.

    Une seule base pour tous les tests de migration : la créer coûte plusieurs secondes.
    """
    from sqlalchemy_utils import create_database, database_exists, drop_database

    from nutriscope.db.migrate import database_url, upgrade
    from nutriscope.options import db_credentials

    credentials = db_credentials()
    if credentials is None:
        pytest.skip("aucun mot de passe PostgreSQL configuré")
    # Délai de connexion borné : sans lui, un serveur absent fait attendre le test indéfiniment
    url = database_url("nutriscope_test_migrations", **credentials).update_query_dict({"connect_timeout": "10"})
    try:
        if database_exists(url):
            drop_database(url)
        create_database(url)
    except OperationalError:
        pytest.skip("PostgreSQL injoignable")
    engine = create_engine(url)
    try:
        upgrade(engine)
        yield engine
    finally:
        engine.dispose()
        drop_database(url)


def check_constraints(connection, schema: str) -> dict[tuple[str, str], str]:
    """Les CHECK d'un schéma PostgreSQL, telles que PostgreSQL les a enregistrées (forme normalisée)."""
    rows = connection.execute(text(
        "SELECT c.relname, k.conname, pg_get_constraintdef(k.oid) FROM pg_constraint k "
        "JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = k.connamespace "
        "WHERE k.contype = 'c' AND n.nspname = :schema"), {"schema": schema})
    return {(table, name): definition for table, name, definition in rows}


def test_migrations_build_the_schema_of_the_models(migrated_engine):
    """Tables, colonnes, types, clés, index, extension et fonction : ce qu'``alembic check`` sait comparer."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from nutriscope.db import sql_objects

    sql_objects.register()
    with migrated_engine.connect() as connection:
        # include_schemas : option lue par alembic_utils (fournie par env.py lors d'une vraie autogénération)
        context = MigrationContext.configure(connection, opts={"include_schemas": False})
        assert compare_metadata(context, Base.metadata) == []
        assert {index["name"] for index in inspect(connection).get_indexes("products")} >= {
            "idx_product_name", "idx_product_name_search", "idx_product_name_words"}


def test_migrations_build_the_check_constraints_of_the_models(migrated_engine):
    """Les CHECK, qu'Alembic ne compare pas : une borne changée dans ``schema.py`` sans migration échoue ici.

    Les modèles sont créés tels quels (``create_all``) dans un schéma à part, puis leurs CHECK sont
    comparées à celles de la base migrée. Les deux passent par PostgreSQL, qui les écrit sous la même
    forme : ``BETWEEN 0 AND 100`` devient ``((fat_100g >= (0)::numeric) AND (fat_100g <= (100)::numeric))``.
    """
    with migrated_engine.connect() as connection:
        connection.execute(text(f"CREATE SCHEMA {REFERENCE_SCHEMA}"))
        Base.metadata.create_all(connection.execution_options(schema_translate_map={None: REFERENCE_SCHEMA}))
        migrated = check_constraints(connection, "public")
        expected = check_constraints(connection, REFERENCE_SCHEMA)
        connection.rollback()                     # le schéma de référence disparaît avec la transaction

    assert len(expected) == 19                 # 18 contraintes du catalogue + chk_report_kind (0002)
    missing = {key: expected[key] for key in expected.keys() - migrated.keys()}
    extra = {key: migrated[key] for key in migrated.keys() - expected.keys()}
    changed = {key: (migrated[key], expected[key]) for key in expected.keys() & migrated.keys()
               if migrated[key] != expected[key]}
    assert (missing, extra, changed) == ({}, {}, {}), (
        "Les CHECK de la base migrée diffèrent des modèles : écrire une migration "
        "(op.drop_constraint puis op.create_check_constraint)")


def test_reset_brings_the_database_back_to_head(migrated_engine):
    from nutriscope.db.migrate import current_revision, reset

    head = current_revision(migrated_engine)
    reset(migrated_engine)                        # downgrade base, puis upgrade head
    assert current_revision(migrated_engine) == head
