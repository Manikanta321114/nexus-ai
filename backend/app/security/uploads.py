"""Hardened image upload validation, EXIF stripping, and thumbnail generation."""

from __future__ import annotations

import hashlib
import io
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageOps, UnidentifiedImageError


ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP"}
MAX_DIMENSION = 4096
THUMB_SIZE = (384, 384)
# Cap decoded pixel count (~40MP) to prevent decompression bombs on 8 GB laptops
Image.MAX_IMAGE_PIXELS = 40_000_000


@dataclass
class SanitizedUpload:
    image_id: str
    original_filename: str
    stored_filename: str
    file_path: Path
    thumb_path: Path
    mime_type: str
    size_bytes: int
    width: int
    height: int
    sha256: str


async def save_sanitized_upload(
    file: UploadFile,
    uploads_dir: Path,
    thumbs_dir: Path,
    max_bytes: int,
) -> SanitizedUpload:
    """Read upload with streaming size limit, verify image integrity, strip EXIF, and store."""
    raw_name = Path(file.filename or "upload.png").name
    ext = Path(raw_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "INVALID_FILE_TYPE",
                "message": "Only PNG, JPG, JPEG, and WebP images are supported.",
            },
        )

    chunks: list[bytes] = []
    total = 0
    chunk_size = 256 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={
                    "error_code": "FILE_TOO_LARGE",
                    "message": f"Uploaded image exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
                },
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error_code": "EMPTY_FILE", "message": "Uploaded file is empty."},
        )

    # First pass: strict verification of image structure & format magic bytes
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_check:
            fmt = (img_check.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error_code": "INVALID_IMAGE_FORMAT",
                        "message": "File content does not match a valid PNG, JPEG, or WebP image.",
                    },
                )
            img_check.verify()
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "CORRUPT_OR_UNSAFE_IMAGE",
                "message": "Uploaded file could not be verified as a safe image.",
            },
        ) from exc

    # Second pass: re-decode, normalize orientation, cap dimensions, strip EXIF/metadata
    image_id = str(uuid.uuid4())
    uploads_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        if max(img.width, img.height) > MAX_DIMENSION:
            img.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)

        # Preserve alpha channel cleanly if present, otherwise RGB
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        clean_mode = "RGBA" if has_alpha else "RGB"
        clean_img = img.convert(clean_mode)

        # Store sanitized PNG (for lossless alpha/reference fidelity) or JPEG
        if fmt == "JPEG" and not has_alpha:
            out_ext = ".jpg"
            save_fmt = "JPEG"
            mime_type = "image/jpeg"
            save_kwargs = {"quality": 92, "optimize": True}
        elif fmt == "WEBP":
            out_ext = ".webp"
            save_fmt = "WEBP"
            mime_type = "image/webp"
            save_kwargs = {"quality": 92}
        else:
            out_ext = ".png"
            save_fmt = "PNG"
            mime_type = "image/png"
            save_kwargs = {"optimize": True}

        stored_filename = f"{image_id}{out_ext}"
        file_path = uploads_dir / stored_filename
        buf = io.BytesIO()
        clean_img.save(buf, format=save_fmt, **save_kwargs)
        clean_bytes = buf.getvalue()
        file_path.write_bytes(clean_bytes)

        width, height = clean_img.size
        sha256 = hashlib.sha256(clean_bytes).hexdigest()

        # Generate lightweight 384x384 WebP thumbnail for lazy gallery
        thumb_img = clean_img.copy()
        thumb_img.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
        thumb_path = thumbs_dir / f"up_{image_id}.webp"
        thumb_img.save(thumb_path, format="WEBP", quality=80)

    return SanitizedUpload(
        image_id=image_id,
        original_filename=raw_name[:200],
        stored_filename=stored_filename,
        file_path=file_path,
        thumb_path=thumb_path,
        mime_type=mime_type,
        size_bytes=len(clean_bytes),
        width=width,
        height=height,
        sha256=sha256,
    )


def create_generated_thumbnail(source_bytes: bytes, thumbs_dir: Path, image_id: str) -> tuple[Path, int, int]:
    """Inspect generated image bytes and write a lightweight 384x384 WebP thumbnail."""
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(source_bytes)) as img:
        width, height = img.size
        thumb = img.convert("RGBA" if img.mode in ("RGBA", "LA") else "RGB")
        thumb.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
        thumb_path = thumbs_dir / f"gen_{image_id}.webp"
        thumb.save(thumb_path, format="WEBP", quality=80)
    return thumb_path, width, height
