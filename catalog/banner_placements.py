from dataclasses import dataclass


@dataclass(frozen=True)
class Placement:
    label: str
    desktop: tuple[int, int]
    mobile: tuple[int, int] | None
    carousel: bool = False


CATEGORY_RAIL = "home.category.rail"
PLACEMENTS = {
    "home.hero.carousel": Placement("Main hero carousel", (810, 520), (810, 520), carousel=True),
    "home.hero.side.top": Placement("Hero side top", (360, 249), None),
    "home.hero.side.bottom": Placement("Hero side bottom", (360, 249), None),
    "home.featured.sidebar": Placement("Featured products sidebar", (310, 480), (310, 480)),
    "home.featured.strip": Placement("Before Trending Products", (1530, 183), (900, 300)),
    "home.promotions.left": Placement("Promotional row left", (494, 250), (494, 250)),
    "home.promotions.center": Placement("Promotional row center", (494, 250), (494, 250)),
    "home.promotions.right": Placement("Promotional row right", (494, 250), (494, 250)),
    "home.weekly.left": Placement("Deal of the Week left", (266, 489), (266, 489)),
    "home.weekly.right": Placement("Deal of the Week right", (266, 489), (266, 489)),
    "home.presale.strip": Placement("Before On Sale Products", (1530, 183), (1530, 183)),
    CATEGORY_RAIL: Placement("Parent category banner", (1530, 380), (900, 300)),
}
