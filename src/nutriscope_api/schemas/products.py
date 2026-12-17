"""DTO des produits : fiche, score expliqué, substituts.

Les noms de champs reprennent ceux de la fiche commune à l'assistant et aux outils
(``nutriscope.catalog.build_fiche``) : le front et l'assistant parlent le même langage.
Une valeur inconnue vaut ``null``, jamais 0.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Grade = Literal["A", "B", "C", "D", "E"]
NutriscoreSource = Literal["officiel", "predit", "donnees_insuffisantes", "indisponible"]

# Code-barres officiel : EAN-8, UPC-A (12 chiffres) ou EAN-13, comme la contrainte de la table products
BARCODE_PATTERN = r"^(\d{8}|\d{12}|\d{13})$"
EXAMPLE_CODE = "3017620422003"


class NutrientsDTO(BaseModel):
    """Valeurs pour 100 g (``null`` = non renseigné)."""

    kcal: float | None = Field(default=None, examples=[539.0])
    lipides: float | None = Field(default=None, examples=[30.9])
    satures: float | None = Field(default=None, examples=[10.6])
    sucres: float | None = Field(default=None, examples=[56.3])
    sel: float | None = Field(default=None, examples=[0.107])
    fibres: float | None = Field(default=None, examples=[None])
    proteines: float | None = Field(default=None, examples=[6.3])


class ExtraNutrientsDTO(BaseModel):
    kj: float | None = None
    glucides: float | None = None
    fruits_legumes_pct: float | None = Field(default=None, description="Fruits, légumes, légumineuses (%)")


class ImageDTO(BaseModel):
    """Une photo Open Food Facts : pleine taille et miniature (l'une peut manquer)."""

    url: str | None = Field(default=None, examples=["https://images.openfoodfacts.org/images/products/301/762/042/2003/front_fr.633.400.jpg"])
    miniature: str | None = Field(default=None, examples=["https://images.openfoodfacts.org/images/products/301/762/042/2003/front_fr.633.200.jpg"])


class ImagesDTO(BaseModel):
    """Les photos du produit (``null`` : pas de photo). Licence CC BY-SA, contributeurs Open Food Facts."""

    produit: ImageDTO | None = Field(default=None, description="Face avant de l'emballage")
    ingredients: ImageDTO | None = Field(default=None, description="Liste d'ingrédients")
    nutrition: ImageDTO | None = Field(default=None, description="Tableau nutritionnel")


class ProductDTO(BaseModel):
    """La fiche produit."""

    code: str = Field(examples=[EXAMPLE_CODE])
    nom: str | None = Field(examples=["Nutella"])
    denomination: str | None = Field(default=None, description="Dénomination légale (Open Food Facts)",
                                     examples=["Pâte à tartiner aux noisettes et au cacao"])
    marque: str | None = Field(examples=["ferrero"])
    nutriscore: Grade | None = Field(description="Lettre du Nutri-Score (``null`` : non calculé)", examples=["E"])
    score_nutriscore: int | None = Field(description="Points du Nutri-Score (plus c'est bas, mieux c'est)",
                                         examples=[26])
    nova: int | None = Field(description="Groupe NOVA (1 à 4 : degré de transformation)", examples=[4])
    rayon: str | None = Field(description="Groupe PNNS 1", examples=["Sugary snacks"])
    categorie: str | None = Field(description="Groupe PNNS 2", examples=["Sweets"])
    quantite: str | None = Field(examples=["400 g"])
    labels: list[str] = Field(default_factory=list, examples=[["sans gluten"]])
    ingredients: str | None = Field(default=None, description="Liste d'ingrédients (texte d'Open Food Facts)",
                                    examples=["Sucre, huile de palme, noisettes 13 %, cacao maigre 7,4 %…"])
    images: ImagesDTO = Field(default_factory=ImagesDTO)
    nutriments: NutrientsDTO
    nutriments_complementaires: ExtraNutrientsDTO
    donnees_incompletes: bool = Field(description="Vrai si le Nutri-Score officiel ou un nutriment de la fiche manque")
    nutriscore_source: NutriscoreSource = Field(
        default="officiel",
        description="D'où vient la lettre : ``officiel`` (Open Food Facts), ``predit`` (modèle, voir ``confiance``), "
                    "``donnees_insuffisantes`` (trop peu de nutriments, ou confiance sous le seuil : lettre ``null``), "
                    "``indisponible`` (modèle non chargé)", examples=["officiel"])
    confiance: float | None = Field(
        default=None, ge=0, le=1,
        description="Probabilité donnée par le modèle à la lettre estimée (``null`` pour un score officiel)",
        examples=[None])


class ProductPageDTO(BaseModel):
    """Une page du catalogue. Page suivante : ``offset + limit``, tant que ce nombre reste inférieur à ``total``."""

    total: int = Field(ge=0, description="Nombre de produits qui passent les filtres (toutes pages)",
                       examples=[5316])
    limit: int = Field(examples=[20])
    offset: int = Field(examples=[0])
    produits: list[ProductDTO]


class ScoreDTO(BaseModel):
    """Le Nutri-Score d'un produit et les éléments qui l'expliquent.

    Le Nutri-Score additionne des points **à limiter** (énergie, sucres, graisses saturées, sel)
    et retranche des points **à favoriser** (fibres, protéines, fruits et légumes) : les deux
    listes de nutriments ci-dessous sont ces composantes, pour 100 g.
    """

    code: str = Field(examples=[EXAMPLE_CODE])
    nom: str | None = Field(examples=["Nutella"])
    nutriscore: Grade | None = Field(examples=["E"])
    score_nutriscore: int | None = Field(examples=[26])
    nova: int | None = Field(examples=[4])
    eco_score: str | None = Field(description="Note environnementale (``a-plus`` à ``f``)", examples=["d"])
    a_limiter: dict[str, float | None] = Field(
        description="Composantes défavorables, pour 100 g",
        examples=[{"kcal": 539.0, "satures": 10.6, "sucres": 56.3, "sel": 0.107}])
    a_favoriser: dict[str, float | None] = Field(
        description="Composantes favorables, pour 100 g",
        examples=[{"fibres": None, "proteines": 6.3, "fruits_legumes_pct": None}])
    donnees_incompletes: bool
    nutriscore_source: NutriscoreSource = Field(
        default="officiel",
        description="D'où vient la lettre : ``officiel`` (Open Food Facts), ``predit`` (modèle, voir ``confiance``), "
                    "``donnees_insuffisantes`` (trop peu de nutriments, ou confiance sous le seuil : lettre ``null``), "
                    "``indisponible`` (modèle non chargé)", examples=["officiel"])
    confiance: float | None = Field(
        default=None, ge=0, le=1,
        description="Probabilité donnée par le modèle à la lettre estimée (``null`` pour un score officiel)",
        examples=[None])


class SubstituteDTO(BaseModel):
    rang: int = Field(ge=1, examples=[1])
    code: str = Field(examples=["3175681105393"])
    nom: str | None = Field(examples=["Pâte à tartiner noisettes"])
    marque: str | None = Field(examples=["jardin bio"])
    nutriscore: Grade | None = Field(examples=["C"])
    distance: float = Field(description="Distance nutritionnelle au produit d'origine (plus petit = plus proche)",
                            examples=[0.42])
    labels: list[str] = Field(default_factory=list, examples=[["organic"]])
    labels_partages: int = Field(description="Labels de qualité partagés avec le produit d'origine", examples=[0])


class SubstitutesDTO(BaseModel):
    """Les substituts **mieux notés** du même rayon, du meilleur au moins bon. Une liste vide n'est pas une erreur
    (produit déjà classé A, ou aucun produit assez proche)."""

    code: str = Field(examples=[EXAMPLE_CODE])
    substituts: list[SubstituteDTO]
