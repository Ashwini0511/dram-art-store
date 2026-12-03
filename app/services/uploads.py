"""Secure image uploads: extension + size + real content sniffing, random filenames."""
import os
import uuid

from flask import current_app

SIGNATURES = {
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "png": [b"\x89PNG\r\n\x1a\n"],
    "webp": [b"RIFF"],  # plus b"WEBP" at offset 8, checked below
}


class UploadError(ValueError):
    pass


def _sniff_ok(ext, head):
    if not any(head.startswith(sig) for sig in SIGNATURES[ext]):
        return False
    return head[8:12] == b"WEBP" if ext == "webp" else True


def save_image(file_storage, subfolder, allowed=None, private=True):
    """Validate and store one uploaded image. Returns the stored relative path ('sub/uuid.ext')."""
    cfg = current_app.config
    allowed = allowed or cfg["ALLOWED_IMAGE_EXTENSIONS"]
    name = file_storage.filename or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in allowed or ext not in SIGNATURES:
        raise UploadError(f"'{name[:40]}' is not an allowed image type ({', '.join(sorted(allowed))}).")
    head = file_storage.stream.read(16)
    file_storage.stream.seek(0)
    if not _sniff_ok(ext, head):
        raise UploadError(f"'{name[:40]}' doesn't look like a real {ext.upper()} image.")
    data = file_storage.stream.read(cfg["MAX_IMAGE_BYTES"] + 1)
    if len(data) > cfg["MAX_IMAGE_BYTES"]:
        raise UploadError(f"'{name[:40]}' is larger than {cfg['MAX_IMAGE_BYTES'] // (1024 * 1024)} MB.")
    if not data:
        raise UploadError("That file is empty.")
    root = cfg["PRIVATE_UPLOAD_FOLDER"] if private else cfg["UPLOAD_FOLDER"]
    folder = os.path.join(root, subfolder)
    os.makedirs(folder, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{'jpg' if ext == 'jpeg' else ext}"
    with open(os.path.join(folder, stored), "wb") as fh:
        fh.write(data)
    return f"{subfolder}/{stored}"


def save_video(file_storage, subfolder="videos"):
    """Validate and store one public video (MP4 or WebM). Returns the stored relative path."""
    cfg = current_app.config
    name = file_storage.filename or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in cfg["ALLOWED_VIDEO_EXTENSIONS"]:
        raise UploadError(f"'{name[:40]}' is not an allowed video type (mp4, webm).")
    head = file_storage.stream.read(16)
    file_storage.stream.seek(0)
    real = head[4:8] == b"ftyp" if ext == "mp4" else head.startswith(b"\x1a\x45\xdf\xa3")
    if not real:
        raise UploadError(f"'{name[:40]}' doesn't look like a real {ext.upper()} video.")
    data = file_storage.stream.read(cfg["MAX_VIDEO_BYTES"] + 1)
    if len(data) > cfg["MAX_VIDEO_BYTES"]:
        raise UploadError(f"'{name[:40]}' is larger than {cfg['MAX_VIDEO_BYTES'] // (1024 * 1024)} MB.")
    folder = os.path.join(cfg["UPLOAD_FOLDER"], subfolder)
    os.makedirs(folder, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(folder, stored), "wb") as fh:
        fh.write(data)
    return f"{subfolder}/{stored}"


def delete_file(rel_path, private=True):
    cfg = current_app.config
    root = cfg["PRIVATE_UPLOAD_FOLDER"] if private else cfg["UPLOAD_FOLDER"]
    full = os.path.normpath(os.path.join(root, rel_path))
    if full.startswith(os.path.normpath(root)) and os.path.exists(full):
        os.remove(full)
