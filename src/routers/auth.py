import os
from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse, FileResponse
from werkzeug.utils import secure_filename

from core.config import UPLOAD_ROOT, ALLOWED_IMAGE_EXTENSIONS, MAX_PROFIL_BYTES
from core.database import get_db_connection
from core.templates import templates, flash
from utils.security import generate_password_hash, check_password_hash
from core.config import BASE_DIR, UPLOAD_ROOT, ALLOWED_IMAGE_EXTENSIONS, MAX_PROFIL_BYTES

router = APIRouter(tags=["Auth & Umum"])


@router.get("/", name="index")
async def index(request: Request):
    if 'user_id' in request.session:
        role = request.session.get('role')
        if role in ('admin', 'kaprodi'):
            return RedirectResponse(url='/dashboard/admin', status_code=303)
        elif role == 'dosen':
            return RedirectResponse(url='/dashboard/dosen', status_code=303)
        elif role == 'mahasiswa':
            return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)
    return RedirectResponse(url='/login', status_code=303)


@router.get("/login", name="login")
async def login_get(request: Request):
    return templates.TemplateResponse(
        request=request, name='auth.html', context={'mode': 'login'}
    )


@router.post("/login")
async def login_post(
    request: Request,
    username: str = Form(...),
    password: str = Form(...)
):
    clean_username = username.strip()
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE username = %s", (clean_username,))
            user = cursor.fetchone()
    finally:
        conn.close()

    if user and check_password_hash(user['password'], password):
        request.session['user_id'] = user['id']
        request.session['username'] = user['username']
        request.session['nama'] = user['nama']
        request.session['role'] = user['role']
        request.session['foto_profil'] = user.get('foto_profil')

        if user['role'] in ('admin', 'kaprodi'):
            return RedirectResponse(url='/dashboard/admin', status_code=303)
        elif user['role'] == 'dosen':
            return RedirectResponse(url='/dashboard/dosen', status_code=303)
        else:
            return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)
    else:
        flash(request, "Login Gagal! Username atau Password salah.", "danger")
        return templates.TemplateResponse(
            request=request, name='auth.html', context={'mode': 'login'}
        )


@router.get("/register", name="register")
async def register_get(request: Request):
    return templates.TemplateResponse(
        request=request, name='auth.html', context={'mode': 'register'}
    )


@router.post("/register")
async def register_post(
    request: Request,
    username: str = Form(...),
    nama: str = Form(...),
    password: str = Form(...),
    role: str = Form(...)
):
    clean_username = username.strip()
    clean_nama = nama.strip()
    clean_role = role.strip()

    if clean_role not in ('mahasiswa', 'dosen'):
        flash(request, "Role registrasi tidak valid.", "danger")
        return templates.TemplateResponse(
            request=request, name='auth.html', context={'mode': 'register'}
        )

    if len(password) < 4:
        flash(request, "Password minimal 4 karakter.", "danger")
        return templates.TemplateResponse(
            request=request, name='auth.html', context={'mode': 'register'}
        )

    hashed_password = generate_password_hash(password)
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE username = %s", (clean_username,))
            if cursor.fetchone():
                flash(request, "NPM / NIDN / Username sudah terdaftar!", "danger")
                return templates.TemplateResponse(
                    request=request, name='auth.html', context={'mode': 'register'}
                )

            cursor.execute(
                "INSERT INTO users (username, password, nama, role) VALUES (%s, %s, %s, %s)",
                (clean_username, hashed_password, clean_nama, clean_role)
            )
            user_id = cursor.lastrowid

            if clean_role == 'dosen':
                cursor.execute(
                    "INSERT INTO dosen (id_dosen, max_kuota, kuota_terpakai, max_kuota_ta, kuota_terpakai_ta) VALUES (%s, 2, 0, 4, 0)",
                    (user_id,)
                )

            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal registrasi: {e}", "danger")
        return templates.TemplateResponse(
            request=request, name='auth.html', context={'mode': 'register'}
        )
    finally:
        conn.close()

    flash(request, "Registrasi berhasil! Silakan login dengan akun kamu.", "success")
    return RedirectResponse(url='/login', status_code=303)


@router.get("/logout", name="logout")
async def logout(request: Request):
    request.session.clear()
    flash(request, "Kamu berhasil logout.", "info")
    return RedirectResponse(url='/login', status_code=303)


@router.get("/api/status-kp")
async def api_status_kp(request: Request):
    if 'user_id' not in request.session:
        return JSONResponse({"status": "unauthorized"}, status_code=401)
    return JSONResponse({
        "status": "ok",
        "user_id": request.session.get('user_id'),
        "role": request.session.get('role')
    })


@router.get("/uploads/{folder}/{filename}")
async def serve_uploaded_file(request: Request, folder: str, filename: str):
    if 'user_id' not in request.session:
        raise HTTPException(status_code=401, detail="Unauthorized")

    allowed_folders = {'proposal', 'logbook', 'sidang', 'profil', 'ta'}
    if folder not in allowed_folders:
        raise HTTPException(status_code=404, detail="Folder tidak ditemukan")

    safe_name = secure_filename(filename)
    file_path = os.path.join(UPLOAD_ROOT, folder, safe_name)
    if not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="File tidak ditemukan")

    return FileResponse(file_path)

@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    favicon_path = os.path.join(BASE_DIR, "static", "img", "logo_sikap.png")
    if os.path.isfile(favicon_path):
        return FileResponse(favicon_path, media_type="image/png")
    raise HTTPException(status_code=404)