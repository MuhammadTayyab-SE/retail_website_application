import os
from io import BytesIO
from tempfile import NamedTemporaryFile

from django.core.files.storage import FileSystemStorage
from django.http import FileResponse, Http404
from django.utils.cache import get_conditional_response
from django.utils.http import quote_etag
from PIL import Image, ImageOps

IMAGE_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
SMALL_COPY_FOLDER = "small-copies"


def small_copy_name(name):
    return f"{SMALL_COPY_FOLDER}/{name}.webp"


class PhotoStorage(FileSystemStorage):
    """Uploads, each with a smaller copy made the first time a page shows it."""

    def delete(self, name):
        super().delete(name)
        super().delete(small_copy_name(name))


def small_copy(image, width):
    """Open a WebP copy for web pages, or None when the upload has to be shown as it is."""
    storage, name = image.storage, small_copy_name(image.name)
    if storage.exists(name):
        return storage.open(name)
    try:
        with storage.open(image.name) as source, Image.open(source) as picture:
            if getattr(picture, "is_animated", False):
                return None
            profile = picture.info.get("icc_profile")
            # The copy has no camera orientation tag, so turn the pixels themselves.
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((width, width * 4))
            if picture.mode not in ("RGB", "RGBA"):
                transparent = picture.has_transparency_data
                if picture.mode == "CMYK":
                    profile = None
                picture = picture.convert("RGBA" if transparent else "RGB")
            output = BytesIO()
            picture.save(output, "WEBP", quality=82, icc_profile=profile)
    except FileNotFoundError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    path = storage.path(name)
    temporary = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as file:
            temporary = file.name
            file.write(output.getvalue())
        os.replace(temporary, path)
    except OSError:
        # Another visitor may be reading the same new copy. This one still gets its picture.
        if temporary and os.path.exists(temporary):
            os.remove(temporary)
    output.seek(0)
    return output


def image_response(request, image, width):
    """Send an uploaded picture at web size. Browsers keep it but check access each time."""
    if not image:
        raise Http404
    content_type = IMAGE_TYPES.get(image.name.rsplit(".", 1)[-1].lower())
    if not content_type or not image.storage.exists(image.name):
        raise Http404
    # Uploads get a new random name when they are replaced, so the name identifies the content.
    etag = quote_etag(f"{image.name}-{width}")
    response = get_conditional_response(request, etag=etag)
    if response is None:
        try:
            copy = small_copy(image, width)
            response = FileResponse(
                copy or image.storage.open(image.name),
                content_type="image/webp" if copy else content_type,
            )
        except FileNotFoundError as exc:
            raise Http404 from exc
        response["ETag"] = etag
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-cache"
    return response
