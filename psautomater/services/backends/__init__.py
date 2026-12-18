import sys

from PIL import Image

from psautomater.models.engine import EngineKind, ImageFitMode


def is_engine_available(engine: EngineKind) -> bool:
    """Return True if `engine` can run on the current OS."""

    if engine == EngineKind.COM:
        return sys.platform == "win32"

    return True


def fit_image_to_bounds(
    image: Image.Image,
    target_width: int,
    target_height: int,
    fit_mode: ImageFitMode = ImageFitMode.FIT,
) -> Image.Image:
    """Scale and position an image into target bounding dimensions.

    Args:
        image: PIL Image to be resized and positioned.
        target_width: Target bounding width in pixels.
        target_height: Target bounding height in pixels.
        fit_mode: How to scale and position the image within the target bounds.
    """

    if fit_mode == ImageFitMode.NONE or target_width <= 0 or target_height <= 0:
        return image

    img_w, img_h = image.size
    if img_w <= 0 or img_h <= 0:
        return image

    if fit_mode == ImageFitMode.STRETCH:
        if img_w == target_width and img_h == target_height:
            return image
        return image.resize((target_width, target_height), Image.Resampling.LANCZOS)

    if img_w == target_width and img_h == target_height and image.mode == "RGBA":
        return image

    scale = min(target_width / img_w, target_height / img_h)
    new_w = max(1, int(round(img_w * scale)))
    new_h = max(1, int(round(img_h * scale)))

    resized = image.resize((new_w, new_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (target_width, target_height), (0, 0, 0, 0))
    offset_x = (target_width - new_w) // 2
    offset_y = (target_height - new_h) // 2
    canvas.paste(resized, (offset_x, offset_y))
    return canvas
