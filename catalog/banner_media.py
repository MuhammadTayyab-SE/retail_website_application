from pathlib import PurePosixPath

from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_safe

from catalog.banner_placements import CATEGORY_RAIL, PLACEMENTS
from catalog.banners import publication_candidates
from catalog.image_files import image_response

BANNER_WIDTHS = {"desktop": 1920, "mobile": 900}


def banner_image_response(request, banner, device):
    if device not in BANNER_WIDTHS:
        raise Http404
    return image_response(request, getattr(banner, f"{device}_image"), BANNER_WIDTHS[device])


@require_safe
def public_banner_image(request, pk, device, version):
    if device not in ("desktop", "mobile"):
        raise Http404
    candidates = publication_candidates(timezone.now()).filter(
        Q(placement__in=PLACEMENTS.keys() - {CATEGORY_RAIL})
        | Q(
            placement=CATEGORY_RAIL,
            placement_category__is_active=True,
            placement_category__parent__isnull=True,
        )
    )
    banner = get_object_or_404(candidates, pk=pk)
    if device == "mobile" and not PLACEMENTS[banner.placement].mobile:
        raise Http404
    image = getattr(banner, f"{device}_image")
    if not image or PurePosixPath(image.name).stem != version:
        raise Http404
    return banner_image_response(request, banner, device)
