import os
import uuid
from fastapi import UploadFile
from werkzeug.utils import secure_filename
from core.config import ALLOWED_PDF_EXTENSIONS, UPLOAD_ROOT


def allowed_file(filename: str, allowed_exts: set[str] = ALLOWED_PDF_EXTENSIONS) -> bool:
    return bool(filename) and '.' in filename and filename.rsplit('.', 1)[1].lower() in allowed_exts


def safe_remove_file(file_path: str | None):
    if file_path and os.path.exists(file_path):
        try:
            os.remove(file_path)
        except OSError:
            pass


async def save_validated_upload(
    upload: UploadFile | None,
    target_dir: str,
    prefix: str,
    allowed_exts: set[str],
    max_bytes: int,
    label: str,
    required: bool = False
) -> tuple[str | None, str | None, str | None]:
    if not upload or not upload.filename:
        if required:
            return None, None, f"{label} wajib diunggah!"
        return None, None, None

    ext_label = ", ".join(f".{e.upper()}" for e in sorted(allowed_exts))
    if not allowed_file(upload.filename, allowed_exts):
        return None, None, f"Format {label} harus berupa file {ext_label}!"

    content = await upload.read()
    if not content:
        return None, None, f"File {label} kosong, silakan pilih file yang valid."

    max_mb = max_bytes // (1024 * 1024)
    if len(content) > max_bytes:
        return None, None, f"Ukuran {label} maksimal {max_mb} MB!"

    ext = upload.filename.rsplit('.', 1)[1].lower()
    unique_suffix = uuid.uuid4().hex[:8]
    safe_prefix = secure_filename(prefix) or "file"
    filename = secure_filename(f"{safe_prefix}_{unique_suffix}.{ext}")
    os.makedirs(target_dir, exist_ok=True)
    file_path = os.path.join(target_dir, filename)

    with open(file_path, "wb") as buffer:
        buffer.write(content)

    return filename, file_path, None


def hitung_ukuran_uploads() -> str:
    total_bytes = 0
    for root, _, files in os.walk(UPLOAD_ROOT):
        for f in files:
            fp = os.path.join(root, f)
            if os.path.isfile(fp):
                total_bytes += os.path.getsize(fp)
    if total_bytes < 1024 * 1024:
        return f"{round(total_bytes / 1024, 1)} KB"
    return f"{round(total_bytes / (1024 * 1024), 2)} MB"