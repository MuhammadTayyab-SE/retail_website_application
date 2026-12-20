from django.http import FileResponse, Http404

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
