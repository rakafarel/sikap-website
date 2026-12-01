import os
from fastapi import APIRouter, Request, Form, File, UploadFile
from fastapi.responses import RedirectResponse

from core.config import UPLOAD_PROFIL, ALLOWED_IMAGE_EXTENSIONS, MAX_PROFIL_BYTES
from core.database import get_db_connection
from core.templates import templates, flash
from utils.security import require_role, generate_password_hash, check_password_hash
from utils.files import save_validated_upload, safe_remove_file
from utils.akademik import get_sidebar_mahasiswa_context

router = APIRouter(prefix="/profil", tags=["Profil Pengguna"])


@router.get("", name="profil")
async def profil_page(request: Request):
    guard = require_role(request, ('mahasiswa', 'dosen', 'admin', 'kaprodi'))
    if guard:
        return guard

    user_id = request.session['user_id']
    role = request.session.get('role')

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            extra_data = {}
            if role == 'dosen':
                cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (user_id,))
                extra_data['dosen'] = cursor.fetchone()
            elif role == 'mahasiswa':
                extra_data.update(get_sidebar_mahasiswa_context(cursor, user_id))
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='profil.html',
        context={
            'user': user,
            **extra_data
        }
    )


@router.post("/upload-foto")
async def profil_upload_foto(
    request: Request,
    foto: UploadFile = File(...)
):
    guard = require_role(request, ('mahasiswa', 'dosen', 'admin', 'kaprodi'))
    if guard:
        return guard

    user_id = request.session['user_id']
    filename, file_path, err = await save_validated_upload(
        upload=foto,
        target_dir=UPLOAD_PROFIL,
        prefix=f"profil_{user_id}",
        allowed_exts=ALLOWED_IMAGE_EXTENSIONS,
        max_bytes=MAX_PROFIL_BYTES,
        label="Foto Profil",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/profil', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT foto_profil FROM users WHERE id = %s", (user_id,))
            old_row = cursor.fetchone()
            old_foto = old_row.get('foto_profil') if old_row else None

            cursor.execute("UPDATE users SET foto_profil = %s WHERE id = %s", (filename, user_id))
            conn.commit()

        if old_foto and old_foto != filename:
            safe_remove_file(os.path.join(UPLOAD_PROFIL, old_foto))

        request.session['foto_profil'] = filename
        flash(request, "Foto profil berhasil diperbarui.", "success")
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal memperbarui foto profil: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/profil', status_code=303)


@router.post("/update-biodata")
async def profil_update_biodata(
    request: Request,
    nama: str = Form(...),
    email: str = Form(""),
    no_hp: str = Form("")
):
    guard = require_role(request, ('mahasiswa', 'dosen', 'admin', 'kaprodi'))
    if guard:
        return guard

    user_id = request.session['user_id']
    clean_nama = nama.strip()
    if not clean_nama:
        flash(request, "Nama lengkap tidak boleh kosong.", "danger")
        return RedirectResponse(url='/profil', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            try:
                cursor.execute(
                    "UPDATE users SET nama = %s, email = %s, no_hp = %s WHERE id = %s",
                    (clean_nama, email.strip() or None, no_hp.strip() or None, user_id)
                )
            except Exception:
                cursor.execute("UPDATE users SET nama = %s WHERE id = %s", (clean_nama, user_id))
            conn.commit()
        request.session['nama'] = clean_nama
        flash(request, "Biodata profil berhasil diperbarui.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui biodata: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/profil', status_code=303)


@router.post("/update-password")
async def profil_update_password(
    request: Request,
    password_lama: str = Form(...),
    password_baru: str = Form(...),
    konfirmasi_password: str = Form(...)
):
    guard = require_role(request, ('mahasiswa', 'dosen', 'admin', 'kaprodi'))
    if guard:
        return guard

    if len(password_baru) < 4:
        flash(request, "Password baru minimal 4 karakter.", "danger")
        return RedirectResponse(url='/profil', status_code=303)

    if password_baru != konfirmasi_password:
        flash(request, "Konfirmasi password baru tidak cocok.", "danger")
        return RedirectResponse(url='/profil', status_code=303)

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT password FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            if not user or not check_password_hash(user['password'], password_lama):
                flash(request, "Password lama yang dimasukkan salah.", "danger")
                return RedirectResponse(url='/profil', status_code=303)

            hashed = generate_password_hash(password_baru)
            cursor.execute("UPDATE users SET password = %s WHERE id = %s", (hashed, user_id))
            conn.commit()
        flash(request, "Password berhasil diubah.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal mengubah password: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/profil', status_code=303)