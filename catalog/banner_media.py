from pathlib import PurePosixPath

from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_safe

from catalog.banner_placements import CATEGORY_RAIL, PLACEMENTS
from catalog.banners import publication_candidates

IMAGE_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def banner_image_response(banner, device):
    if device not in ("desktop", "mobile"):
        raise Http404
    image = getattr(banner, f"{device}_image")
    if not image:
        raise Http404
    content_type = IMAGE_TYPES.get(image.name.rsplit(".", 1)[-1].lower())
    if not content_type:
        raise Http404
    try:
        response = FileResponse(image.open("rb"), content_type=content_type)
    except FileNotFoundError as exc:
        raise Http404 from exc
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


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
    return banner_image_response(banner, device)
