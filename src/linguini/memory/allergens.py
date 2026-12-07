"""The 14 EU allergens and the Hungarian and English words that name them."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from linguini.inventory.units import normalize_name


class Allergen(StrEnum):
    """One of the 14 allergens EU food law requires labels for."""

    GLUTEN = "gluten"
    DAIRY = "dairy"
    EGG = "egg"
    NUTS = "nuts"
    PEANUTS = "peanuts"
    SOY = "soy"
    FISH = "fish"
    SHELLFISH = "shellfish"
    SESAME = "sesame"
    CELERY = "celery"
    MUSTARD = "mustard"
    LUPIN = "lupin"
    SULPHITES = "sulphites"
    MOLLUSCS = "molluscs"


_WORDS: dict[Allergen, tuple[str, ...]] = {
    Allergen.GLUTEN: (
        "gluten",
        "glutén",
        "wheat",
        "búza",
        "barley",
        "árpa",
        "rye",
        "rozs",
        "spelt",
        "tönköly",
        "coeliac",
        "celiac",
        "cöliákia",
        "lisztérzékenység",
    ),
    Allergen.DAIRY: (
        "dairy",
        "milk",
        "tej",
        "tejtermék",
        "tejtermékek",
        "tejfehérje",
        "lactose",
        "laktóz",
        "casein",
        "kazein",
    ),
    Allergen.EGG: ("egg", "eggs", "tojás"),
    Allergen.NUTS: (
        "nuts",
        "nut",
        "tree nuts",
        "tree nut",
        "dió",
        "diófélék",
        "héjas gyümölcs",
        "héjas gyümölcsök",
        "hazelnut",
        "mogyoró",
        "walnut",
        "almond",
        "mandula",
        "cashew",
        "kesudió",
        "pistachio",
        "pisztácia",
        "pecan",
        "pekándió",
        "brazil nut",
        "macadamia",
    ),
    Allergen.PEANUTS: ("peanuts", "peanut", "földimogyoró", "amerikai mogyoró"),
    Allergen.SOY: ("soy", "soya", "soybean", "soybeans", "szója", "szójabab"),
    Allergen.FISH: ("fish", "hal", "halak"),
    Allergen.SHELLFISH: (
        "shellfish",
        "crustacean",
        "crustaceans",
        "rákfélék",
        "rák",
        "shrimp",
        "garnéla",
        "garnélarák",
        "prawn",
        "prawns",
        "crab",
        "lobster",
        "homár",
    ),
    Allergen.SESAME: ("sesame", "szezám", "szezámmag"),
    Allergen.CELERY: ("celery", "celeriac", "zeller"),
    Allergen.MUSTARD: ("mustard", "mustár"),
    Allergen.LUPIN: ("lupin", "lupine", "csillagfürt"),
    Allergen.SULPHITES: (
        "sulphites",
        "sulphite",
        "sulfites",
        "sulfite",
        "szulfit",
        "szulfitok",
        "sulphur dioxide",
        "sulfur dioxide",
        "kén-dioxid",
    ),
    Allergen.MOLLUSCS: (
        "molluscs",
        "mollusc",
        "mollusks",
        "mollusk",
        "puhatestűek",
        "mussels",
        "kagyló",
        "oyster",
        "osztriga",
        "squid",
        "tintahal",
        "octopus",
        "polip",
        "snail",
        "csiga",
    ),
}
_LOOKUP: dict[str, Allergen] = {normalize_name(word): code for code, words in _WORDS.items() for word in words}
_LONGEST = max(len(word.split()) for word in _LOOKUP)


def allergen_of(text: str) -> Allergen | None:
    """The allergen a word or phrase names, such as ``Allergen.PEANUTS`` for ``peanut butter``.

    Longer phrases win, so ``amerikai mogyoró`` is a peanut, not a tree nut.

    Returns:
        The allergen, or None when the text names none.
    """
    words = normalize_name(text).split()
    for size in range(min(_LONGEST, len(words)), 0, -1):
        for start in range(len(words) - size + 1):
            phrase = " ".join(words[start : start + size])
            if found := _LOOKUP.get(phrase):
                return found
    return None


def canonical_allergens(values: Iterable[str]) -> list[str]:
    """A recipe's allergen labels, mapped to allergen codes where they name one.

    Returns:
        Sorted, unique labels; unknown labels are kept in lowercase.
    """
    out: set[str] = set()
    for value in values:
        if not value.strip():
            continue
        found = allergen_of(value)
        out.add(found.value if found else value.strip().lower()[:40])
    return sorted(out)
