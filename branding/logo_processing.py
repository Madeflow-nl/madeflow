"""
Logo processing service for BrandKit.

Handles automatic resize, optimization, EXIF stripping, and format
normalization when a logo is uploaded via the admin.

Design decisions:
- Max longest side: 512px (retina-proof, not excessive)
- Never upscale (makes quality worse)
- JPEG stays JPEG, PNG stays PNG
- Exotic formats (BMP, TIFF, GIF) convert to PNG
- EXIF metadata stripped for privacy and filesize
- Max input dimensions: 4096x4096 (prevent memory issues)
- Max file size: 5 MB
- SVG explicitly blocked (Pillow cannot process SVG)
- Corrupt / unreadable files: raise ValidationError (never pass through)
"""

from __future__ import annotations

import io

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.translation import gettext
from PIL import Image, ImageOps

from core.logging import get_logger

logger = get_logger(__name__)

# Processing constants
MAX_LONGEST_SIDE = 512
MAX_INPUT_DIMENSION = 4096
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB
JPEG_QUALITY = 85
# Formats that stay as-is; everything else converts to PNG
KEEP_FORMATS = {"JPEG", "PNG"}
# Extensions that are explicitly blocked (even if they pass MIME sniffing)
BLOCKED_EXTENSIONS = {".svg"}


def validate_logo_dimensions(image: Image.Image) -> None:
    """
    Validate that logo dimensions are within acceptable limits.

    Raises ValidationError if either dimension exceeds MAX_INPUT_DIMENSION.
    This prevents memory issues with extremely large images.

    Args:
        image: Pillow Image object to validate.

    Raises:
        ValidationError: If image dimensions exceed the maximum.
    """
    width, height = image.size
    if width > MAX_INPUT_DIMENSION or height > MAX_INPUT_DIMENSION:
        raise ValidationError(
            gettext("Logo is te groot (%(breedte)sx%(hoogte)spx). Maximaal %(max)sx%(max)spx.")
            % {"breedte": width, "hoogte": height, "max": MAX_INPUT_DIMENSION}
        )


def validate_logo_file_size(file_field: object) -> None:
    """Validate that the uploaded file does not exceed MAX_FILE_SIZE.

    Args:
        file_field: Django FieldFile or InMemoryUploadedFile.

    Raises:
        ValidationError: If file exceeds 5 MB.
    """
    file_field.seek(0, 2)  # type: ignore[attr-defined]
    size: int = file_field.tell()  # type: ignore[attr-defined]
    file_field.seek(0)  # type: ignore[attr-defined]
    if size > MAX_FILE_SIZE:
        size_mb = size / (1024 * 1024)
        raise ValidationError(
            gettext("Bestand is te groot (%(mb)s MB). Maximaal 5 MB.") % {"mb": f"{size_mb:.1f}"}
        )


def validate_logo_file_type(file_field: object) -> None:
    """Block SVG and other unsupported file extensions.

    Args:
        file_field: Django FieldFile or InMemoryUploadedFile.

    Raises:
        ValidationError: If the file extension is blocked.
    """
    name: str = getattr(file_field, "name", "") or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if f".{ext}" in BLOCKED_EXTENSIONS:
        raise ValidationError(
            gettext("SVG-bestanden worden niet ondersteund. Gebruik een PNG of JPG bestand.")
        )


def _determine_output_format(image: Image.Image) -> str:
    """
    Determine the output format for the processed logo.

    JPEG and PNG are kept as-is. All other formats (BMP, TIFF, GIF, etc.)
    are converted to PNG.

    Args:
        image: Pillow Image object.

    Returns:
        Pillow format string ("JPEG" or "PNG").
    """
    original_format = image.format or "PNG"
    if original_format in KEEP_FORMATS:
        return original_format
    return "PNG"


def _ensure_correct_mode(image: Image.Image, output_format: str) -> Image.Image:
    """
    Ensure the image mode is compatible with the output format.

    JPEG does not support alpha channels (RGBA/LA/PA). If saving as JPEG,
    composite the image onto a white background first.

    PNG supports all modes, so no conversion is needed.

    Args:
        image: Pillow Image object.
        output_format: Target format ("JPEG" or "PNG").

    Returns:
        Image with a compatible mode for the output format.
    """
    if output_format == "JPEG" and image.mode in ("RGBA", "LA", "PA", "P"):
        # Composite onto white background
        background = Image.new("RGB", image.size, (255, 255, 255))
        if image.mode == "P":
            image = image.convert("RGBA")
        background.paste(image, mask=image.split()[-1] if "A" in image.mode else None)
        return background
    if output_format == "JPEG" and image.mode != "RGB":
        return image.convert("RGB")
    return image


def _resize_image(image: Image.Image) -> Image.Image:
    """
    Resize image so the longest side is at most MAX_LONGEST_SIDE.

    Never upscales. Preserves aspect ratio using LANCZOS resampling.

    Args:
        image: Pillow Image object.

    Returns:
        Resized image (or original if already small enough).
    """
    width, height = image.size
    longest = max(width, height)

    if longest <= MAX_LONGEST_SIDE:
        return image

    ratio = MAX_LONGEST_SIDE / longest
    new_width = int(width * ratio)
    new_height = int(height * ratio)
    return image.resize((new_width, new_height), Image.Resampling.LANCZOS)


def _apply_exif_orientation(image: Image.Image) -> Image.Image:
    """Pas de EXIF-orientatie toe zodat de pixels rechtop staan (niveau 0).

    Moet VOOR ``_strip_exif`` draaien: het strippen gooit alle metadata weg,
    inclusief de orientatie-flag. Zonder deze stap blijft een scheef-geuploade
    foto scheef. No-op als er geen (niet-triviale) orientatie-flag is.
    Zie ``docs/features/foto-rotatie.md``.

    NB (ADR-0001, besluit 1A uit PLAN_FOTO_ROTATIE_EDITOR): deze helper hoort
    bewust in dit bestand ook al staat het boven de 400-regel-richtlijn. Dit is
    de canonieke image-processing-module; een aparte file zou de samenhang
    breken. De minimale groei is in tests/architecture_baseline.json vastgelegd.
    """
    return ImageOps.exif_transpose(image)


def _strip_exif(image: Image.Image) -> Image.Image:
    """
    Strip EXIF and other metadata from the image.

    Creates a clean copy without any metadata. This protects privacy
    (GPS data, camera info) and reduces file size.

    Args:
        image: Pillow Image object.

    Returns:
        Clean image without metadata.
    """
    clean = Image.new(image.mode, image.size)
    clean.putdata(list(image.getdata()))
    return clean


def _save_to_buffer(image: Image.Image, output_format: str) -> io.BytesIO:
    """
    Save image to an in-memory buffer with format-specific optimization.

    Args:
        image: Pillow Image object.
        output_format: Target format ("JPEG" or "PNG").

    Returns:
        BytesIO buffer with the encoded image.
    """
    buffer = io.BytesIO()
    save_kwargs: dict[str, object] = {"optimize": True}

    if output_format == "JPEG":
        save_kwargs["quality"] = JPEG_QUALITY

    image.save(buffer, format=output_format, **save_kwargs)
    buffer.seek(0)
    return buffer


def _make_output_filename(output_format: str, prefix: str = "logo") -> str:
    """Generate a clean, predictable output filename.

    Args:
        output_format: Pillow format string ("JPEG" or "PNG").
        prefix: Filename prefix (e.g. "logo" or "packbon_logo").

    Returns:
        Sanitized filename string.
    """
    ext = "jpg" if output_format == "JPEG" else "png"
    return f"{prefix}.{ext}"


FAVICON_SIZE = 96
APPLE_TOUCH_ICON_SIZE = 180

HERO_MAX_LONGEST_SIDE = 1920
SHOWCASE_MAX_LONGEST_SIDE = 800


def _resize_hero_image(image: Image.Image) -> Image.Image:
    """Resize image so the longest side is at most HERO_MAX_LONGEST_SIDE.

    Same as _resize_image but with a higher limit suitable for full-width
    hero background images.

    Args:
        image: Pillow Image object.

    Returns:
        Resized image (or original if already small enough).
    """
    width, height = image.size
    longest = max(width, height)

    if longest <= HERO_MAX_LONGEST_SIDE:
        return image

    ratio = HERO_MAX_LONGEST_SIDE / longest
    new_width = int(width * ratio)
    new_height = int(height * ratio)
    return image.resize((new_width, new_height), Image.Resampling.LANCZOS)


def process_hero_image(
    file_field: object, *, name_prefix: str = "hero_image"
) -> ContentFile[bytes]:
    """Process a hero image: validate, resize, optimize, strip metadata.

    Same pipeline as process_logo but resizes to max 1920px (hero images are
    full-width background images, much larger than logos).

    Args:
        file_field: Django FieldFile or InMemoryUploadedFile with image data.
        name_prefix: Output filename prefix.

    Returns:
        ContentFile with processed image.

    Raises:
        ValidationError: If the file is invalid, too large, blocked format,
            or dimensions exceed limit.
    """
    validate_logo_file_size(file_field)
    validate_logo_file_type(file_field)

    try:
        file_field.seek(0)  # type: ignore[attr-defined]
        image = Image.open(file_field)  # type: ignore[arg-type]
        image.load()
    except Exception:
        raise ValidationError(
            gettext(
                "Bestand kon niet worden geopend als afbeelding. Gebruik een PNG of JPG bestand."
            )
        ) from None

    validate_logo_dimensions(image)

    output_format = _determine_output_format(image)
    oriented = _apply_exif_orientation(image)
    processed = _strip_exif(oriented)
    processed = _resize_hero_image(processed)
    processed = _ensure_correct_mode(processed, output_format)

    buffer = _save_to_buffer(processed, output_format)
    filename = _make_output_filename(output_format, prefix=name_prefix)

    return ContentFile(buffer.read(), name=filename)


def _resize_showcase_image(image: Image.Image) -> Image.Image:
    """Resize image so the longest side is at most SHOWCASE_MAX_LONGEST_SIDE.

    Suitable for showcase card images (displayed at ~420px, 800px allows
    retina quality without being excessive).

    Args:
        image: Pillow Image object.

    Returns:
        Resized image (or original if already small enough).
    """
    width, height = image.size
    longest = max(width, height)

    if longest <= SHOWCASE_MAX_LONGEST_SIDE:
        return image

    ratio = SHOWCASE_MAX_LONGEST_SIDE / longest
    new_width = int(width * ratio)
    new_height = int(height * ratio)
    return image.resize((new_width, new_height), Image.Resampling.LANCZOS)


def process_showcase_image(
    file_field: object, *, name_prefix: str = "showcase"
) -> ContentFile[bytes]:
    """Process a showcase card image: validate, resize, optimize, strip metadata.

    Same pipeline as process_hero_image but resizes to max 800px (showcase
    images are displayed at ~420px, 800px is retina-proof).

    Args:
        file_field: Django FieldFile or InMemoryUploadedFile with image data.
        name_prefix: Output filename prefix.

    Returns:
        ContentFile with processed image.

    Raises:
        ValidationError: If the file is invalid, too large, blocked format,
            or dimensions exceed limit.
    """
    validate_logo_file_size(file_field)
    validate_logo_file_type(file_field)

    try:
        file_field.seek(0)  # type: ignore[attr-defined]
        image = Image.open(file_field)  # type: ignore[arg-type]
        image.load()
    except Exception:
        raise ValidationError(
            gettext(
                "Bestand kon niet worden geopend als afbeelding. Gebruik een PNG of JPG bestand."
            )
        ) from None

    validate_logo_dimensions(image)

    output_format = _determine_output_format(image)
    oriented = _apply_exif_orientation(image)
    processed = _strip_exif(oriented)
    processed = _resize_showcase_image(processed)
    processed = _ensure_correct_mode(processed, output_format)

    buffer = _save_to_buffer(processed, output_format)
    filename = _make_output_filename(output_format, prefix=name_prefix)

    return ContentFile(buffer.read(), name=filename)


# Verzendmails: brede strook bovenaan (536 px breed in de mail, 2x voor retina) en een
# vierkantje voor het ronde fotootje bij de groet (44 px, 4x). Bijsnijden gebeurt hier,
# want mailclients (Gmail) kunnen een foto niet zelf bijsnijden (object-fit).
VERZENDMAIL_STROOK = (1072, 536)
VERZENDMAIL_ROND = (176, 176)


def process_verzendmail_fotos(
    file_field: object, *, name_prefix: str = "verzendmail"
) -> tuple[ContentFile[bytes], ContentFile[bytes]]:
    """Valideer, zet recht, strip metadata en snijd bij tot (strook, vierkantje).

    Center-crop met ``ImageOps.fit``, zoals de logo-favicon (docs/features/verzendkoppeling.md).
    Altijd JPEG, ook bij een PNG-upload: licht genoeg voor in een mail.

    Raises:
        ValidationError: ongeldig, te groot of geblokkeerd bestand.
    """
    validate_logo_file_size(file_field)
    validate_logo_file_type(file_field)
    try:
        file_field.seek(0)  # type: ignore[attr-defined]
        image = Image.open(file_field)  # type: ignore[arg-type]
        image.load()
    except Exception:
        raise ValidationError(
            gettext(
                "Bestand kon niet worden geopend als afbeelding. Gebruik een PNG of JPG bestand."
            )
        ) from None
    validate_logo_dimensions(image)
    # Altijd JPEG: een foto als PNG weegt in een mail al snel een halve MB of meer
    # (8 okt: 674 KB voor de strook); transparantie wordt wit (_ensure_correct_mode).
    output_format = "JPEG"
    basis = _strip_exif(_apply_exif_orientation(image))
    uit = []
    for maat, deel in ((VERZENDMAIL_STROOK, "strook"), (VERZENDMAIL_ROND, "rond")):
        bijgesneden = ImageOps.fit(basis, maat, method=Image.Resampling.LANCZOS)
        buffer = _save_to_buffer(_ensure_correct_mode(bijgesneden, output_format), output_format)
        naam = _make_output_filename(output_format, prefix=f"{name_prefix}-{deel}")
        uit.append(ContentFile(buffer.read(), name=naam))
    return uit[0], uit[1]


def process_welcome_image(
    file_field: object, *, name_prefix: str = "welcome"
) -> ContentFile[bytes]:
    """Process a welcome image: validate, resize, optimize, strip metadata.

    Same pipeline as process_showcase_image (max 800px, EXIF strip).

    Args:
        file_field: Django FieldFile or InMemoryUploadedFile with image data.
        name_prefix: Output filename prefix.

    Returns:
        ContentFile with processed image.

    Raises:
        ValidationError: If the file is invalid, too large, blocked format,
            or dimensions exceed limit.
    """
    validate_logo_file_size(file_field)
    validate_logo_file_type(file_field)

    try:
        file_field.seek(0)  # type: ignore[attr-defined]
        image = Image.open(file_field)  # type: ignore[arg-type]
        image.load()
    except Exception:
        raise ValidationError(
            gettext(
                "Bestand kon niet worden geopend als afbeelding. Gebruik een PNG of JPG bestand."
            )
        ) from None

    validate_logo_dimensions(image)

    output_format = _determine_output_format(image)
    oriented = _apply_exif_orientation(image)
    processed = _strip_exif(oriented)
    processed = _resize_showcase_image(processed)
    processed = _ensure_correct_mode(processed, output_format)

    buffer = _save_to_buffer(processed, output_format)
    filename = _make_output_filename(output_format, prefix=name_prefix)

    return ContentFile(buffer.read(), name=filename)


def _resize_to_square(image: Image.Image, size: int) -> Image.Image:
    """Resize image to a square of the given size, maximising logo area.

    Steps:
    1. Trim transparent/near-white padding so the logo fills the frame.
    2. Center-crop to a square (crops the longer side evenly).
    3. Resize to the target *size* with LANCZOS resampling.

    Args:
        image: Pillow Image object (should already be stripped/clean).
        size: Target square dimension in pixels (e.g. 96, 180).

    Returns:
        Square RGBA image of the requested size.
    """
    from PIL import ImageOps

    img = image.convert("RGBA")

    # 1. Trim transparent padding (getbbox ignores fully-transparent pixels)
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)

    # 2. Center-crop to square using ImageOps.fit
    img = ImageOps.fit(img, (size, size), method=Image.Resampling.LANCZOS)

    return img


def generate_favicon(image: Image.Image) -> ContentFile[bytes]:
    """Generate a 96x96 PNG favicon from a logo image.

    Args:
        image: Pillow Image object (already opened and loaded).

    Returns:
        ContentFile with the 32x32 PNG favicon.
    """
    square = _resize_to_square(image, FAVICON_SIZE)
    buffer = io.BytesIO()
    square.save(buffer, format="PNG", optimize=True)
    buffer.seek(0)
    return ContentFile(buffer.read(), name="favicon.png")


def generate_apple_touch_icon(image: Image.Image) -> ContentFile[bytes]:
    """Generate a 180x180 PNG apple-touch-icon from a logo image.

    Args:
        image: Pillow Image object (already opened and loaded).

    Returns:
        ContentFile with the 180x180 PNG apple-touch-icon.
    """
    square = _resize_to_square(image, APPLE_TOUCH_ICON_SIZE)
    buffer = io.BytesIO()
    square.save(buffer, format="PNG", optimize=True)
    buffer.seek(0)
    return ContentFile(buffer.read(), name="apple-touch-icon.png")


def process_logo(file_field: object, *, name_prefix: str = "logo") -> ContentFile[bytes]:
    """Process a logo image: validate, resize, optimize, strip metadata.

    This is the main entry point called from BrandKit.save().

    Processing pipeline:
    1. Validate file size (max 5 MB)
    2. Block SVG and other unsupported extensions
    3. Open and decode with Pillow
    4. Validate dimensions (max 4096x4096)
    5. Determine output format (keep JPEG/PNG, convert others to PNG)
    6. Strip EXIF metadata
    7. Resize to max 512px longest side (no upscaling)
    8. Ensure correct color mode for output format
    9. Save with optimization

    Args:
        file_field: Django FieldFile or InMemoryUploadedFile with image data.
        name_prefix: Output filename prefix (default "logo", use
            "packbon_logo" for packbon).

    Returns:
        ContentFile with processed image.

    Raises:
        ValidationError: If the file is invalid, too large, blocked format,
            or dimensions exceed 4096x4096.
    """
    validate_logo_file_size(file_field)
    validate_logo_file_type(file_field)

    try:
        file_field.seek(0)  # type: ignore[attr-defined]
        image = Image.open(file_field)  # type: ignore[arg-type]
        image.load()  # Force full decode to catch corrupt files early
    except Exception:
        raise ValidationError(
            gettext(
                "Bestand kon niet worden geopend als afbeelding. Gebruik een PNG of JPG bestand."
            )
        ) from None

    # Validate dimensions (raises ValidationError)
    validate_logo_dimensions(image)

    output_format = _determine_output_format(image)
    oriented = _apply_exif_orientation(image)
    processed = _strip_exif(oriented)
    processed = _resize_image(processed)
    processed = _ensure_correct_mode(processed, output_format)

    buffer = _save_to_buffer(processed, output_format)
    filename = _make_output_filename(output_format, prefix=name_prefix)

    return ContentFile(buffer.read(), name=filename)
