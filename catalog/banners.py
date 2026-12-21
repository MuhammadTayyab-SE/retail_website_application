from itertools import batched
from pathlib import PurePosixPath
from urllib.parse import urlencode

from django.db.models import Exists, Q
from django.urls import reverse
from django.utils import timezone

from catalog.banner_placements import CATEGORY_RAIL, PLACEMENTS
from catalog.models import Banner, Brand, Product
from catalog.shop_targeting import apply_catalog_targeting


def publication_candidates(now):
    return Banner.objects.filter(
        Q(publication=Banner.Publication.MANUAL)
        | (
            Q(publication=Banner.Publication.SCHEDULED)
            & (Q(starts_at__isnull=True) | Q(starts_at__lte=now))
            & (Q(ends_at__isnull=True) | Q(ends_at__gt=now))
        ),
        is_active=True,
        archived_at__isnull=True,
    ).exclude(desktop_image="")


def banner_parameters(banner):
    if banner.target_mode == Banner.Targeting.ALL:
        return {}
    parameters = {key: tuple(ids) for key, ids in sorted(banner.target_ids.items())}
    if banner.sale_only:
        parameters["sale"] = "sale"
    if banner.min_price is not None:
        parameters["min_price"] = banner.min_price
    if banner.max_price is not None:
        parameters["max_price"] = banner.max_price
    return parameters


def matching_banner_ids(banners, categories, *, known_products=None):
    """Evaluate each distinct target once without loading matching catalog rows."""
    if not banners:
        return set()
    specs = {banner.pk: tuple(banner_parameters(banner).items()) for banner in banners}
    category_ids = {entry["category"].pk for entry in categories}
    subcategories = {
        entry["category"].pk for entry in categories if entry["category"].parent_id is not None
    }
    products = Product.objects.visible(category_ids=category_ids)
    brand_targets = {pk for banner in banners for pk in banner.target_ids.get("brand", [])}
    product_targets = {pk for banner in banners for pk in banner.target_ids.get("product", [])}
    references = {
        "category": category_ids,
        "subcategory": subcategories,
        "brand": set(Brand.objects.filter(pk__in=brand_targets).values_list("pk", flat=True)),
        "product": set(Product.objects.filter(pk__in=product_targets).values_list("pk", flat=True)),
    }
    outcomes = {}
    if known_products is not None:
        outcomes[()] = known_products
    for banner in banners:
        if banner.target_mode == Banner.Targeting.FILTERED and not specs[banner.pk]:
            continue
        for field, ids in banner.target_ids.items():
            if not set(ids).issubset(references[field]):
                outcomes[specs[banner.pk]] = False
                break
    valid_specs = dict.fromkeys(
        specs[banner.pk]
        for banner in banners
        if specs[banner.pk] or banner.target_mode == Banner.Targeting.ALL
    )
    unresolved = (spec for spec in valid_specs if spec not in outcomes)
    products = products.with_selling_price()
    anchor = Banner.objects.filter(pk=banners[0].pk).order_by()
    for chunk in batched(unresolved, 24):
        annotations = {
            f"target_{index}": Exists(apply_catalog_targeting(products, dict(spec), categories))
            for index, spec in enumerate(chunk)
        }
        flags = anchor.annotate(**annotations).values_list(*annotations).first()
        if flags is not None:
            outcomes.update(zip(chunk, flags, strict=True))
    return {
        banner.pk
        for banner in banners
        if outcomes.get(specs[banner.pk], False)
        and (specs[banner.pk] or banner.target_mode == Banner.Targeting.ALL)
    }


def resolve_banners(categories, *, category_id=None, known_products=None, now=None):
    candidates = publication_candidates(now or timezone.now())
    if category_id is None:
        candidates = candidates.filter(placement__in=PLACEMENTS.keys() - {CATEGORY_RAIL})
    else:
        candidates = candidates.filter(placement=CATEGORY_RAIL, placement_category_id=category_id)
    banners = list(candidates)
    matching = matching_banner_ids(banners, categories, known_products=known_products)
    groups = {}
    for banner in banners:
        if banner.pk in matching:
            groups.setdefault(banner.placement, []).append(banner)
    resolved = {}
    for placement, group in groups.items():
        if PLACEMENTS[placement].carousel:
            selection = sorted(group, key=lambda item: (item.display_order, item.pk))
        else:
            promos = [banner for banner in group if not banner.is_default]
            selection = sorted(promos, key=lambda item: (-item.priority, item.pk))[:1]
            if not selection:
                selection = [banner for banner in group if banner.is_default]
        resolved[placement] = [banner_card(banner) for banner in selection]
    return resolved


def banner_card(banner):
    route = reverse("shop")
    parameters = urlencode(banner_parameters(banner), doseq=True)
    card = {"href": f"{route}?{parameters}" if parameters else route, "alt": banner.alt_text}
    for device in ("desktop", "mobile"):
        if device == "mobile" and not PLACEMENTS[banner.placement].mobile:
            continue
        image = getattr(banner, f"{device}_image")
        if image:
            crop = {"x": 50, "y": 50, "zoom": 100} | getattr(banner, f"{device}_crop")
            card[device] = {
                "url": reverse(
                    "banner-artwork", args=[banner.pk, device, PurePosixPath(image.name).stem]
                ),
                "x": crop["x"],
                "y": crop["y"],
                "zoom": crop["zoom"] / 100,
            }
    return card
