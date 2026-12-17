"""Le schéma de la base NutriScope, décrit en classes SQLAlchemy ORM : **source unique** du schéma.

Toute évolution du schéma se fait ici, puis passe par une migration Alembic
(``src/nutriscope/db/migrations``, voir ``nutriscope.db.migrate``) :

    alembic revision --autogenerate -m "ajout de la colonne x"   # relire le fichier généré
    alembic upgrade head

Les contraintes CHECK reprennent les constantes métier de ``nutriscope.schema`` (bornes des
nutriments, grades autorisés, rayons PNNS, longueurs de code-barres, quantité) : la base refuse
ce que le nettoyage aurait laissé passer, avec les mêmes règles. Attention : Alembic ne compare
pas les CHECK. Une borne modifiée dans ``schema.py`` demande une migration écrite à la main
(``op.drop_constraint`` puis ``op.create_check_constraint``) ; si elle manque,
``tests/test_db_schema.py`` échoue.

Ce que ces classes ne décrivent pas, faute d'équivalent ORM : l'extension ``pg_trgm`` et la
fonction SQL ``normalize_text``, déclarées dans ``sql_objects.py`` (suivies elles aussi par
l'autogénération, grâce à ``alembic_utils``).

Certains objets n'existent que sur PostgreSQL (expressions régulières, index GIN sur
``normalize_text``) : ils portent ``ddl_if(dialect="postgresql")``, ce qui permet aux tests de
créer les tables sur SQLite avec ``Base.metadata.create_all``.

Chargement des relations (lectures de l'API), choisi pour qu'une fiche coûte un nombre fixe de
requêtes : ``nutrition`` et ``score`` (au plus une ligne par produit) en ``LEFT JOIN`` dans la
requête du produit ; ``brands`` et ``labels`` (relations n-n) en une requête ``IN`` par relation.

Exemple ::

    product = session.get(Product, "3017620422003")
    product.score.nutriscore_grade                 # 'e'
    [brand.name for brand in product.brands]       # ['ferrero']
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, Numeric, REAL,
                        SmallInteger, String, Table, Text, func, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from nutriscope.catalog import EXTRA_NUTRIENTS, SHEET_NUTRIENTS
from nutriscope.schema import (ENERGY_BOUNDS, ENVIRONMENTAL_SCORE_GRADES, NUTRIENT_BOUNDS, NUTRISCORE_GRADES,
                               PNNS_GROUPS, QUANTITY_DIGIT_PATTERN, QUANTITY_MAX_LENGTH, ROUNDING_TOLERANCE_G,
                               VALID_CODE_LENGTHS)

TAG_NAME_LENGTH = 255
CODE_LENGTH = 50
# Les valeurs nutritionnelles sont des NUMERIC(12,4) : 4 décimales au plus
NUTRIENT_SCALE = 4


class Base(DeclarativeBase):
    pass


# ============================================================================
# CONSTRUCTION DES CONTRAINTES À PARTIR DES CONSTANTES MÉTIER
# ============================================================================

def sql_number(value: float) -> str:
    """Nombre écrit pour le DDL, arrondi à l'échelle des colonnes (``900 * 4.184`` → ``3765.6``)."""
    return f"{round(value, NUTRIENT_SCALE):f}".rstrip("0").rstrip(".")


def sql_list(values: tuple[str, ...]) -> str:
    """Liste SQL de chaînes : ``('a', 'b')``. Les constantes ne contiennent pas d'apostrophe."""
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


def db_column(off_column: str) -> str:
    """Nom de colonne Open Food Facts → nom de colonne de la base (``saturated-fat_100g`` → ``saturated_fat_100g``)."""
    return off_column.replace("-", "_")


# Colonne du DataFrame nettoyé (noms Open Food Facts) → colonne de la table. Utilisées par le
# chargement (``create_database.prepare_tables``) et, dans l'autre sens, par le modèle de
# Nutri-Score servi (``nutriscore_model.features_from_row``).
PRODUCT_COLUMNS = {
    "code": "code",
    "product_name": "name",
    "generic_name": "generic_name",
    "quantity": "quantity",
    "ingredients_text": "ingredients_text",
    "main_category": "main_category",
    "pnns_groups_1": "pnns_group_1",
    "pnns_groups_2": "pnns_group_2",
    "created_t": "created_at",
    "last_modified_t": "last_modified_at",
    "completeness": "completeness",
    "image_url": "image_url",
    "image_small_url": "image_small_url",
    "image_ingredients_url": "image_ingredients_url",
    "image_ingredients_small_url": "image_ingredients_small_url",
    "image_nutrition_url": "image_nutrition_url",
    "image_nutrition_small_url": "image_nutrition_small_url",
}
NUTRITION_COLUMNS = {
    "code": "product_code",
    "energy_100g": "energy_100g",
    "energy-kcal_100g": "energy_kcal_100g",
    "fat_100g": "fat_100g",
    "saturated-fat_100g": "saturated_fat_100g",
    "carbohydrates_100g": "carbohydrates_100g",
    "sugars_100g": "sugars_100g",
    "fiber_100g": "fiber_100g",
    "proteins_100g": "proteins_100g",
    "salt_100g": "salt_100g",
    "sodium_100g": "sodium_100g",
    "fruits-vegetables-legumes_100g": "fruits_vegetables_legumes_100g",
}
SCORE_COLUMNS = {
    "code": "product_code",
    "nutriscore_score": "nutriscore",
    "nutriscore_grade": "nutriscore_grade",
    "nova_group": "nova_group",
    "environmental_score_grade": "environmental_score_grade",
}


def bound_constraint(off_column: str, low: float, high: float) -> CheckConstraint:
    """``chk_<nutriment> CHECK (<colonne> BETWEEN low AND high)``, nommée d'après la colonne sans ``_100g``."""
    column = db_column(off_column)
    return CheckConstraint(f"{column} BETWEEN {sql_number(low)} AND {sql_number(high)}",
                           name=f"chk_{column.removesuffix('_100g')}")


# EAN-8, UPC-A ou EAN-13 : ^([0-9]{8}|[0-9]{12}|[0-9]{13})$
CODE_PATTERN = "^(" + "|".join(f"[0-9]{{{length}}}" for length in VALID_CODE_LENGTHS) + ")$"
# Liens des photos Open Food Facts (face avant, ingrédients, tableau nutritionnel ; pleine taille et miniature)
IMAGE_COLUMNS = ("image_url", "image_small_url", "image_ingredients_url", "image_ingredients_small_url",
                 "image_nutrition_url", "image_nutrition_small_url")


# ============================================================================
# TABLES DE RÉFÉRENCE (tags Open Food Facts) ET TABLES DE RELATION
# ============================================================================

class Tag:
    """Colonnes communes aux tables de référence : un identifiant et un nom unique."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True)          # SERIAL sur PostgreSQL
    # UNIQUE crée déjà un index sur name (<table>_name_key) : pas d'index idx_*_name en plus
    name: Mapped[str] = mapped_column(String(TAG_NAME_LENGTH), unique=True)


class FoodGroup(Tag, Base):
    __tablename__ = "food_groups"


class Category(Tag, Base):
    __tablename__ = "categories"

    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", name="fk_category_parent"))


class Brand(Tag, Base):
    __tablename__ = "brands"


class Additive(Tag, Base):
    __tablename__ = "additives"


class Label(Tag, Base):
    __tablename__ = "labels"


class Allergen(Tag, Base):
    __tablename__ = "allergens"


class Trace(Tag, Base):
    __tablename__ = "traces"


class Country(Tag, Base):
    __tablename__ = "countries"


def relation_table(name: str, reference: str, key: str, product_fk: str, reference_fk: str) -> Table:
    """Table de relation n-n produit ↔ tag : les deux clés, qui forment la clé primaire.

    Les noms des clés étrangères sont ceux du schéma d'origine : ``load_products`` les retire puis
    les recrée autour de la copie.
    """
    return Table(
        name, Base.metadata,
        Column("product_code", ForeignKey("products.code", name=product_fk), primary_key=True),
        Column(key, ForeignKey(f"{reference}.id", name=reference_fk), primary_key=True),
    )


products_food_groups = relation_table("products_food_groups", "food_groups", "food_group_id",
                                      "fk_pfg_product", "fk_pfg_category")
products_categories = relation_table("products_categories", "categories", "category_id",
                                     "fk_pc_product", "fk_pc_category")
products_brands = relation_table("products_brands", "brands", "brand_id", "fk_pb_product", "fk_pb_brand")
products_additives = relation_table("products_additives", "additives", "additive_id",
                                    "fk_pa_product", "fk_pa_additive")
products_labels = relation_table("products_labels", "labels", "label_id", "fk_pl_product", "fk_pl_label")
products_allergens = relation_table("products_allergens", "allergens", "allergen_id",
                                    "fk_pall_product", "fk_pall_allergene")
products_traces = relation_table("products_traces", "traces", "trace_id", "fk_pt_produit", "fk_pt_trace")
products_countries = relation_table("products_countries", "countries", "country_id",
                                    "fk_pco_product", "fk_pco_countries")

# Produits d'une marque (la clé primaire de products_brands commence par product_code)
Index("idx_products_brands_brand", products_brands.c.brand_id)


# ============================================================================
# PRODUIT, NUTRITION, SCORE
# ============================================================================

# NUMERIC(12,4) en base, lu en float : la fiche n'a pas besoin de la précision décimale
Nutrient = Numeric(12, NUTRIENT_SCALE, asdecimal=False)


class Nutrition(Base):
    """Valeurs nutritionnelles pour 100 g. Une valeur inconnue vaut ``None``, jamais 0."""

    __tablename__ = "nutrition"
    __table_args__ = (
        # Bornes de nutriscope.schema : énergie, puis nutriments en g/100 g
        *(bound_constraint(column, low, high)
          for column, (low, high) in {**ENERGY_BOUNDS, **NUTRIENT_BOUNDS}.items()),
        CheckConstraint(f"sugars_100g <= carbohydrates_100g + {sql_number(ROUNDING_TOLERANCE_G)}",
                        name="chk_sugars_within_carbohydrates"),
        CheckConstraint(f"saturated_fat_100g <= fat_100g + {sql_number(ROUNDING_TOLERANCE_G)}",
                        name="chk_saturated_within_fat"),
    )

    product_code: Mapped[str] = mapped_column(ForeignKey("products.code", name="fk_nutrition_produit"),
                                              primary_key=True)
    energy_100g: Mapped[float | None] = mapped_column(Nutrient)
    energy_kcal_100g: Mapped[float | None] = mapped_column(Nutrient)
    fat_100g: Mapped[float | None] = mapped_column(Nutrient)
    saturated_fat_100g: Mapped[float | None] = mapped_column(Nutrient)
    carbohydrates_100g: Mapped[float | None] = mapped_column(Nutrient)
    sugars_100g: Mapped[float | None] = mapped_column(Nutrient)
    fiber_100g: Mapped[float | None] = mapped_column(Nutrient)
    proteins_100g: Mapped[float | None] = mapped_column(Nutrient)
    salt_100g: Mapped[float | None] = mapped_column(Nutrient)
    sodium_100g: Mapped[float | None] = mapped_column(Nutrient)
    fruits_vegetables_legumes_100g: Mapped[float | None] = mapped_column(Nutrient)


class Score(Base):
    __tablename__ = "score"
    __table_args__ = (
        CheckConstraint(f"nutriscore_grade IN {sql_list(NUTRISCORE_GRADES)}", name="chk_nutriscore_grade"),
        CheckConstraint(f"environmental_score_grade IN {sql_list(ENVIRONMENTAL_SCORE_GRADES)}",
                        name="chk_environmental_score_grade"),
    )

    product_code: Mapped[str] = mapped_column(ForeignKey("products.code", name="fk_product_score"),
                                              primary_key=True)
    nutriscore: Mapped[int | None] = mapped_column(Integer)
    nutriscore_grade: Mapped[str | None] = mapped_column(String(16))
    nova_group: Mapped[int | None] = mapped_column(SmallInteger)
    environmental_score_grade: Mapped[str | None] = mapped_column(String(16))


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        # Code-barres officiel (expression régulière : PostgreSQL seulement)
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="chk_product_code").ddl_if(dialect="postgresql"),
        # Quantité : longueur bornée, au moins un chiffre
        CheckConstraint(f"char_length(quantity) <= {QUANTITY_MAX_LENGTH} AND quantity ~ '{QUANTITY_DIGIT_PATTERN}'",
                        name="chk_product_quantity").ddl_if(dialect="postgresql"),
        CheckConstraint(f"pnns_group_1 IN {sql_list(PNNS_GROUPS)}", name="chk_product_pnns_group_1"),
        Index("idx_product_name", "name"),
    )

    code: Mapped[str] = mapped_column(String(CODE_LENGTH), primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    # Dénomination légale (« Pâte à tartiner aux noisettes et au cacao ») ; absente de l'échantillon
    generic_name: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[str | None] = mapped_column(String(QUANTITY_MAX_LENGTH))
    ingredients_text: Mapped[str | None] = mapped_column(Text)
    main_category: Mapped[str | None] = mapped_column(Text)
    pnns_group_1: Mapped[str] = mapped_column(String(64))                     # le rayon
    pnns_group_2: Mapped[str | None] = mapped_column(String(255))
    # Toujours renseignées par le pipeline ; facultatives dans les objets Python (tests de l'API)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_modified_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Complétude de la fiche Open Food Facts (0 à 1,1) : départage les homonymes à la recherche
    completeness: Mapped[float | None] = mapped_column(REAL)
    image_url: Mapped[str | None] = mapped_column(Text)
    image_small_url: Mapped[str | None] = mapped_column(Text)
    image_ingredients_url: Mapped[str | None] = mapped_column(Text)
    image_ingredients_small_url: Mapped[str | None] = mapped_column(Text)
    image_nutrition_url: Mapped[str | None] = mapped_column(Text)
    image_nutrition_small_url: Mapped[str | None] = mapped_column(Text)

    nutrition: Mapped[Nutrition | None] = relationship(lazy="joined")
    score: Mapped[Score | None] = relationship(lazy="joined")
    brands: Mapped[list[Brand]] = relationship(secondary=products_brands, order_by=Brand.name, lazy="selectin")
    labels: Mapped[list[Label]] = relationship(secondary=products_labels, order_by=Label.name, lazy="selectin")

    def to_row(self) -> dict[str, Any]:
        """Le produit à plat, sous les noms de colonnes de la base : la forme qu'attend ``build_fiche``.

        ``build_fiche`` est partagée avec les outils de l'assistant, qui lisent des lignes brutes :
        c'est ici, et pas dans ``build_fiche``, que l'objet est ramené à cette forme.
        """
        row: dict[str, Any] = {
            "code": self.code, "name": self.name, "generic_name": self.generic_name,
            "quantity": self.quantity, "ingredients_text": self.ingredients_text,
            "pnns_group_1": self.pnns_group_1, "pnns_group_2": self.pnns_group_2,
            "brands": [brand.name for brand in self.brands],
            "labels": [label.name for label in self.labels],
        }
        for column in IMAGE_COLUMNS:
            row[column] = getattr(self, column)
        for column in (*SHEET_NUTRIENTS.values(), *EXTRA_NUTRIENTS.values()):
            row[column] = getattr(self.nutrition, column) if self.nutrition else None
        for column in ("nutriscore", "nutriscore_grade", "nova_group", "environmental_score_grade"):
            row[column] = getattr(self.score, column) if self.score else None
        return row


# ============================================================================
# SIGNALEMENTS DES UTILISATEURS (NSP-7)
# Un produit absent du catalogue ou une fiche incohérente, signalés depuis le front. Pas de clé
# étrangère vers products : un produit manquant n'y est justement pas. Aucune donnée personnelle.
# ============================================================================

REPORT_KINDS = ("produit_manquant", "incoherence")
REPORT_MESSAGE_MAX_LENGTH = 500


class ProductReport(Base):
    __tablename__ = "product_reports"
    __table_args__ = (
        CheckConstraint(f"kind IN {sql_list(REPORT_KINDS)}", name="chk_report_kind"),
        Index("idx_report_product_code", "product_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_code: Mapped[str] = mapped_column(String(CODE_LENGTH))
    kind: Mapped[str] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(String(REPORT_MESSAGE_MAX_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


# ============================================================================
# RECHERCHE PAR NOM (catalogue de l'assistant)
# Casse et accents ignorés par la fonction SQL normalize_text (sql_objects.py), même
# correspondance que `normalize_text` de nutriscope/catalog.py. Les index trigrammes (pg_trgm)
# servent les recherches LIKE '%mot%' (mots de 3 caractères ou plus), les index plein texte
# les débuts de mot (mots plus courts : 'lu:*').
# ============================================================================

def _search_indexes(table: str, column) -> None:
    normalized = func.normalize_text(column)
    Index(f"idx_{table}_name_search", normalized.label("normalized"),
          postgresql_using="gin", postgresql_ops={"normalized": "gin_trgm_ops"}).ddl_if(dialect="postgresql")
    Index(f"idx_{table}_name_words", func.to_tsvector(text("'simple'"), normalized),
          postgresql_using="gin").ddl_if(dialect="postgresql")


_search_indexes("product", Product.name)
_search_indexes("brand", Brand.name)
