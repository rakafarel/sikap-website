import os
import io
import uuid
from decimal import Decimal
import csv
from datetime import datetime
from fastapi.responses import Response, StreamingResponse
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Form, File, UploadFile, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from jinja2 import pass_context
import pymysql
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

# Baca .env dari direktori saat ini atau folder induk (sikap-website/.env)
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
PARENT_ENV = os.path.join(BASE_DIR, '..', '.env')
if os.path.exists(os.path.join(BASE_DIR, '.env')):
    load_dotenv(os.path.join(BASE_DIR, '.env'))
elif os.path.exists(PARENT_ENV):
    load_dotenv(PARENT_ENV)
else:
    load_dotenv()

app = FastAPI()

# Middleware Session untuk kompatibilitas session & flash message Flask
app.secret_key = os.getenv('SECRET_KEY', 'default_secret_key')
app.add_middleware(SessionMiddleware, secret_key=app.secret_key)

# --- Konfigurasi folder upload (src/uploads) ---
UPLOAD_ROOT = os.path.join(BASE_DIR, 'uploads')
UPLOAD_FOLDER = os.path.join(UPLOAD_ROOT, 'proposal')
UPLOAD_LOGBOOK = os.path.join(UPLOAD_ROOT, 'logbook')
UPLOAD_SIDANG = os.path.join(UPLOAD_ROOT, 'sidang')
UPLOAD_PROFIL = os.path.join(UPLOAD_ROOT, 'profil')

ALLOWED_PDF_EXTENSIONS = {'pdf'}
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg'}

MAX_PROPOSAL_BYTES = 5 * 1024 * 1024   # 5 MB
MAX_PROGRESS_BYTES = 5 * 1024 * 1024   # 5 MB
MAX_SIDANG_BYTES = 10 * 1024 * 1024    # 10 MB
MAX_PROFIL_BYTES = 2 * 1024 * 1024     # 2 MB

MIN_BIMBINGAN_SEMPRO = 4  # Minimal ACC per pembimbing untuk Sempro
MIN_BIMBINGAN_SIDANG = 8  # Minimal ACC per pembimbing untuk Sidang Akhir

for folder in (UPLOAD_FOLDER, UPLOAD_LOGBOOK, UPLOAD_SIDANG, UPLOAD_PROFIL):
    os.makedirs(folder, exist_ok=True)

# Mount Static Files
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")


# --- CONTEXT PROCESSOR & JINJA2 GLOBALS (KOMPATIBILITAS FLASK) ---

def session_context_processor(request: Request):
    return {"session": request.session}


templates = Jinja2Templates(
    directory=os.path.join(BASE_DIR, "templates"),
    context_processors=[session_context_processor]
)


def custom_url_for(name: str, **path_params):
    try:
        if name == 'static' and 'filename' in path_params:
            path_params['path'] = path_params.pop('filename')
        return app.url_path_for(name, **path_params)
    except Exception:
        return "#"


templates.env.globals['url_for'] = custom_url_for


@pass_context
def get_flashed_messages(context, **kwargs):
    request = context.get("request")
    if request and "_messages" in request.session:
        messages = request.session["_messages"]
        del request.session["_messages"]
        return messages
    return []


def flash(request: Request, message: str, category: str = "info"):
    if "_messages" not in request.session:
        request.session["_messages"] = []
    request.session["_messages"].append((category, message))


templates.env.globals['get_flashed_messages'] = get_flashed_messages


# --- FUNGSI UTILITY & DATABASE ---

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


def get_db_connection():
    return pymysql.connect(
        host=os.getenv('DB_HOST', 'localhost'),
        user=os.getenv('DB_USER', 'root'),
        password=os.getenv('DB_PASSWORD', ''),
        database=os.getenv('DB_NAME', 'db_sidang_kp'),
        cursorclass=pymysql.cursors.DictCursor
    )


def konversi_nilai_huruf(angka: float) -> str:
    if angka >= 85:
        return 'A'
    if angka >= 80:
        return 'A-'
    if angka >= 75:
        return 'B+'
    if angka >= 70:
        return 'B'
    if angka >= 65:
        return 'B-'
    if angka >= 60:
        return 'C+'
    if angka >= 55:
        return 'C'
    if angka >= 40:
        return 'D'
    return 'E'


def cek_sudah_lulus_kp(cursor, user_id: int) -> bool:
    cursor.execute("""
        SELECT id_sidang FROM pendaftaran_sidang
        WHERE id_mahasiswa = %s
          AND status_verifikasi = 'verified'
          AND nilai_akhir IS NOT NULL
          AND TRIM(nilai_akhir) != ''
        LIMIT 1
    """, (user_id,))
    return cursor.fetchone() is not None


def get_ta_logbook_stats(cursor, id_pengajuan_ta: int, id_p1: int, id_p2: int | None) -> dict:
    cursor.execute("""
        SELECT id_dosen_tujuan, tahap, COUNT(*) AS total
        FROM logbook_ta
        WHERE id_pengajuan_ta = %s AND status_acc = 'approved'
        GROUP BY id_dosen_tujuan, tahap
    """, (id_pengajuan_ta,))
    rows = cursor.fetchall()

    stats = {
        'p1_proposal': 0,
        'p2_proposal': 0,
        'p1_akhir': 0,
        'p2_akhir': 0,
        'total_acc': 0,
    }
    for r in rows:
        cnt = int(r['total'])
        stats['total_acc'] += cnt
        dosen_id = int(r['id_dosen_tujuan'])
        tahap = r['tahap']
        if dosen_id == int(id_p1):
            if tahap == 'proposal':
                stats['p1_proposal'] += cnt
            else:
                stats['p1_akhir'] += cnt
        elif id_p2 and dosen_id == int(id_p2):
            if tahap == 'proposal':
                stats['p2_proposal'] += cnt
            else:
                stats['p2_akhir'] += cnt

    stats['p1_total'] = stats['p1_proposal'] + stats['p1_akhir']
    stats['p2_total'] = stats['p2_proposal'] + stats['p2_akhir']
    stats['syarat_sempro_logbook'] = (
        stats['p1_proposal'] >= MIN_BIMBINGAN_SEMPRO and
        (not id_p2 or stats['p2_proposal'] >= MIN_BIMBINGAN_SEMPRO)
    )
    stats['syarat_sidang_logbook'] = (
        stats['p1_total'] >= MIN_BIMBINGAN_SIDANG and
        (not id_p2 or stats['p2_total'] >= MIN_BIMBINGAN_SIDANG)
    )
    return stats


def sinkronisasi_status_ta(cursor, id_pengajuan_ta: int):
    """Perbarui status_ta secara otomatis berdasarkan progres logbook & persetujuan P1/P2."""
    cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s", (id_pengajuan_ta,))
    ta = cursor.fetchone()
    if not ta:
        return

    status_sekarang = ta['status_ta']
    if status_sekarang in ('pending_plotting', 'ditolak', 'terjadwal_sempro', 'terjadwal_sidang', 'revisi_akhir', 'lulus'):
        return

    stats = get_ta_logbook_stats(cursor, id_pengajuan_ta, ta['id_dosen_p1'], ta['id_dosen_p2'])
    has_p2 = bool(ta['id_dosen_p2'])

    if status_sekarang in ('bimbingan_proposal', 'siap_sempro'):
        acc_sempro_ok = bool(ta['acc_sempro_p1']) and (not has_p2 or bool(ta['acc_sempro_p2']))
        if stats['syarat_sempro_logbook'] and acc_sempro_ok:
            if status_sekarang != 'siap_sempro':
                cursor.execute("UPDATE pengajuan_ta SET status_ta = 'siap_sempro' WHERE id_pengajuan = %s", (id_pengajuan_ta,))
        elif status_sekarang != 'bimbingan_proposal':
            cursor.execute("UPDATE pengajuan_ta SET status_ta = 'bimbingan_proposal' WHERE id_pengajuan = %s", (id_pengajuan_ta,))

    elif status_sekarang in ('bimbingan_akhir', 'siap_sidang'):
        acc_sidang_ok = bool(ta['acc_sidang_p1']) and (not has_p2 or bool(ta['acc_sidang_p2']))
        if stats['syarat_sidang_logbook'] and acc_sidang_ok:
            if status_sekarang != 'siap_sidang':
                cursor.execute("UPDATE pengajuan_ta SET status_ta = 'siap_sidang' WHERE id_pengajuan = %s", (id_pengajuan_ta,))
        elif status_sekarang != 'bimbingan_akhir':
            cursor.execute("UPDATE pengajuan_ta SET status_ta = 'bimbingan_akhir' WHERE id_pengajuan = %s", (id_pengajuan_ta,))


def get_sidebar_mahasiswa_context(cursor, user_id: int):
    cursor.execute(
        "SELECT COUNT(*) AS total_acc FROM logbook WHERE id_mahasiswa = %s AND status_acc = 'approved'",
        (user_id,),
    )
    logbook_stat = cursor.fetchone()

    cursor.execute(
        """
        SELECT status_verifikasi, nilai_akhir, tanggal_sidang, waktu_sidang
        FROM pendaftaran_sidang WHERE id_mahasiswa = %s
        ORDER BY id_sidang DESC LIMIT 1
        """,
        (user_id,),
    )
    sidang = cursor.fetchone()

    cursor.execute(
        """
        SELECT status_final, status_ta
        FROM pengajuan_ta WHERE id_mahasiswa = %s
        ORDER BY id_pengajuan DESC LIMIT 1
        """,
        (user_id,),
    )
    pengajuan_ta = cursor.fetchone()

    return {
        "logbook_stat": logbook_stat,
        "sidang": sidang,
        "pengajuan_ta": pengajuan_ta,
    }


def require_role(request: Request, allowed_roles: tuple[str, ...]):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)
    if request.session.get('role') not in allowed_roles:
        return RedirectResponse(url='/login', status_code=303)
    return None


@app.get('/api/status-kp')
async def api_status_kp(request: Request):
    role = request.session.get('role')
    user_id = request.session.get('user_id')

    if not user_id or role != 'mahasiswa':
        return JSONResponse({'lulus': False}, status_code=401 if not user_id else 403)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            lulus = cek_sudah_lulus_kp(cursor, int(user_id))
    finally:
        conn.close()

    return JSONResponse({'lulus': lulus})


# --- ROUTE UTAMA & AUTENTIKASI ---

@app.get('/', name='home')
async def home(request: Request):
    if 'user_id' in request.session and request.session.get('role'):
        role = request.session['role']
        return RedirectResponse(url=f"/dashboard/{role}", status_code=303)
    return RedirectResponse(url="/login", status_code=303)


@app.get('/login', name='login')
async def login_get(request: Request):
    return templates.TemplateResponse(request=request, name='auth.html')


@app.post('/login')
async def login_post(request: Request, username: str = Form(...), password: str = Form(...)):
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE username = %s", (username.strip(),))
            user = cursor.fetchone()
    finally:
        conn.close()

    if user and check_password_hash(user['password'], password):
        request.session['user_id'] = user['id']
        request.session['username'] = user['username']
        request.session['nama'] = user['nama']
        request.session['role'] = user['role']
        return RedirectResponse(url=f"/dashboard/{user['role']}", status_code=303)

    flash(request, "Username atau password salah!", "danger")
    return templates.TemplateResponse(request=request, name='auth.html')


@app.get('/register', name='register')
async def register_get(request: Request):
    return templates.TemplateResponse(request=request, name='auth.html', context={'mode': 'register'})


@app.post('/register')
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
        return templates.TemplateResponse(request=request, name='auth.html', context={'mode': 'register'})

    if len(password) < 4:
        flash(request, "Password minimal 4 karakter.", "danger")
        return templates.TemplateResponse(request=request, name='auth.html', context={'mode': 'register'})

    hashed_password = generate_password_hash(password)
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE username = %s", (clean_username,))
            if cursor.fetchone():
                flash(request, "NPM / NIDN / Username sudah terdaftar!", "danger")
                return templates.TemplateResponse(request=request, name='auth.html', context={'mode': 'register'})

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
        return templates.TemplateResponse(request=request, name='auth.html', context={'mode': 'register'})
    finally:
        conn.close()

    flash(request, "Registrasi berhasil! Silakan login dengan akun kamu.", "success")
    return RedirectResponse(url='/login', status_code=303)


@app.get('/logout', name='logout')
async def logout(request: Request):
    request.session.clear()
    flash(request, "Anda berhasil keluar dari SIKAP.", "info")
    return RedirectResponse(url='/login', status_code=303)


# --- BUKA BERKAS UPLOAD ---

@app.get('/uploads/{folder}/{filename}', name='buka_berkas')
async def buka_berkas(request: Request, folder: str, filename: str):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)

    folders = {
        'proposal': UPLOAD_FOLDER,
        'logbook': UPLOAD_LOGBOOK,
        'sidang': UPLOAD_SIDANG,
        'profil': UPLOAD_PROFIL,
    }
    if folder not in folders:
        raise HTTPException(status_code=404)

    safe_name = os.path.basename(filename)
    if safe_name != filename or not safe_name:
        raise HTTPException(status_code=404)

    base_dir = os.path.abspath(folders[folder])
    file_path = os.path.abspath(os.path.join(base_dir, safe_name))
    if not file_path.startswith(base_dir + os.sep) or not os.path.isfile(file_path):
        raise HTTPException(status_code=404)

    return FileResponse(file_path)


# --- ROUTE DASHBOARD MULTI-ROLE & FITUR MAHASISWA ---

@app.get('/dashboard/mahasiswa', name='dashboard_mahasiswa')
async def dashboard_mahasiswa(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            cursor.execute("""
                SELECT p.*, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_pembimbing p
                LEFT JOIN users u1 ON p.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON p.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON p.id_dosen_p3 = u3.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan = cursor.fetchone()

            cursor.execute("SELECT COUNT(*) AS total_acc FROM logbook WHERE id_mahasiswa = %s AND status_acc = 'approved'", (user_id,))
            logbook_stat = cursor.fetchone()

            cursor.execute("""
                SELECT p.*, d1.nama AS nama_p1, d2.nama AS nama_p2, d3.nama AS nama_p3
                FROM pengajuan_ta p
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id
                LEFT JOIN users d3 ON p.id_dosen_p3 = d3.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan_ta = cursor.fetchone()

            ta_logbook_stat = None
            sidang_ta_aktif = None
            if pengajuan_ta:
                ta_logbook_stat = get_ta_logbook_stats(
                    cursor, pengajuan_ta['id_pengajuan'], pengajuan_ta['id_dosen_p1'], pengajuan_ta['id_dosen_p2']
                )
                cursor.execute("""
                    SELECT * FROM sidang_ta
                    WHERE id_pengajuan_ta = %s
                    ORDER BY id_sidang_ta DESC LIMIT 1
                """, (pengajuan_ta['id_pengajuan'],))
                sidang_ta_aktif = cursor.fetchone()

            cursor.execute("""
                SELECT status_verifikasi, nilai_akhir, tanggal_sidang, waktu_sidang
                FROM pendaftaran_sidang WHERE id_mahasiswa = %s
                ORDER BY id_sidang DESC LIMIT 1
            """, (user_id,))
            sidang = cursor.fetchone()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dashboard_mahasiswa.html',
        context={
            'user': user,
            'pengajuan': pengajuan,
            'pengajuan_ta': pengajuan_ta,
            'ta_logbook_stat': ta_logbook_stat,
            'sidang_ta': sidang_ta_aktif,
            'logbook_stat': logbook_stat,
            'sidang': sidang
        }
    )


@app.get('/mahasiswa/pengajuan', name='mahasiswa_pengajuan')
async def mahasiswa_pengajuan_get(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            cursor.execute("""
                SELECT d.id_dosen, u.nama, d.max_kuota, d.kuota_terpakai
                FROM dosen d
                JOIN users u ON d.id_dosen = u.id
                WHERE d.kuota_terpakai < d.max_kuota
                ORDER BY u.nama ASC
            """)
            daftar_dosen = cursor.fetchall()

            cursor.execute("""
                SELECT p.*, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_pembimbing p
                LEFT JOIN users u1 ON p.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON p.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON p.id_dosen_p3 = u3.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan_saya = cursor.fetchone()
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
    finally:
        conn.close()

    logbook_stat = sidebar_ctx.get("logbook_stat")
    acc_count = int(logbook_stat.get("total_acc", 0)) if logbook_stat else 0
    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_pengajuan.html',
        context={
            'user': user,
            'daftar_dosen': daftar_dosen,
            'pengajuan': pengajuan_saya,
            'logbook_stat': logbook_stat,
            'acc_count': acc_count,
        }
    )


@app.post('/mahasiswa/pengajuan')
async def mahasiswa_pengajuan_post(
    request: Request,
    id_dosen_p1: int = Form(...),
    id_dosen_p2: int = Form(...),
    id_dosen_p3: int = Form(...),
    judul_kp: str = Form(...),
    topik_kp: str = Form(...),
    file_proposal: UploadFile = File(...)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))

    if len({id_dosen_p1, id_dosen_p2, id_dosen_p3}) < 3:
        flash(request, "Pilihan Dosen Pembimbing 1, 2, dan 3 tidak boleh ada yang sama!", "danger")
        return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

    filename, file_path, err = await save_validated_upload(
        upload=file_proposal,
        target_dir=UPLOAD_FOLDER,
        prefix=f"{username}_proposal",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="file proposal",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id_pengajuan FROM pengajuan_pembimbing
                WHERE id_mahasiswa = %s AND status_final NOT IN ('rejected', 'unassigned')
                LIMIT 1
            """, (user_id,))
            if cursor.fetchone():
                safe_remove_file(file_path)
                flash(request, "Anda sudah memiliki pengajuan pembimbing KP yang sedang diproses atau disetujui.", "warning")
                return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

            cursor.execute(
                "SELECT id_dosen FROM dosen WHERE id_dosen IN (%s, %s, %s)",
                (id_dosen_p1, id_dosen_p2, id_dosen_p3)
            )
            valid_dosen_ids = {row['id_dosen'] for row in cursor.fetchall()}
            if not {id_dosen_p1, id_dosen_p2, id_dosen_p3}.issubset(valid_dosen_ids):
                safe_remove_file(file_path)
                flash(request, "Salah satu dosen pembimbing yang dipilih tidak valid.", "danger")
                return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

            cursor.execute("""
                INSERT INTO pengajuan_pembimbing
                (id_mahasiswa, id_dosen_p1, id_dosen_p2, id_dosen_p3, judul_kp, topik_kp, file_proposal, pilihan_aktif, status_p1, status_p2, status_p3, status_final)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'pending', 'in_queue', 'in_queue', 'waiting')
            """, (user_id, id_dosen_p1, id_dosen_p2, id_dosen_p3, judul_kp.strip(), topik_kp.strip(), filename))
            conn.commit()
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal mengirim pengajuan: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)
    finally:
        conn.close()

    flash(request, "Pengajuan Dosen Pembimbing berhasil dikirim!", "success")
    return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)


@app.get('/mahasiswa/pengajuan/reset', name='mahasiswa_pengajuan_reset')
async def mahasiswa_pengajuan_reset(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "DELETE FROM pengajuan_pembimbing WHERE id_mahasiswa = %s AND status_final IN ('rejected', 'unassigned')",
                (user_id,)
            )
            conn.commit()
    finally:
        conn.close()

    flash(request, "Silakan ajukan kembali dosen pembimbing Kerja Praktek dengan pilihan yang baru.", "info")
    return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)


@app.get('/mahasiswa/logbook', name='mahasiswa_logbook')
async def mahasiswa_logbook_get(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            cursor.execute("SELECT * FROM logbook WHERE id_mahasiswa = %s ORDER BY tanggal_bimbingan DESC, id_logbook DESC", (user_id,))
            daftar_logbook = cursor.fetchall()
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
    finally:
        conn.close()

    logbook_stat = sidebar_ctx.get("logbook_stat")
    acc_count = int(logbook_stat.get("total_acc", 0)) if logbook_stat else 0

    return templates.TemplateResponse(
        request=request,
        name="mahasiswa_logbook.html",
        context={
            "user": user,
            "logbook": daftar_logbook,
            "logbook_stat": logbook_stat,
            "acc_count": acc_count,
        },
    )


@app.post('/mahasiswa/logbook')
async def mahasiswa_logbook_post(
    request: Request,
    tanggal_bimbingan: str = Form(...),
    topik_pembahasan: str = Form(...),
    file_progress: UploadFile = File(None)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))
    safe_date = secure_filename(tanggal_bimbingan) or "tanggal"

    filename, file_path, err = await save_validated_upload(
        upload=file_progress,
        target_dir=UPLOAD_LOGBOOK,
        prefix=f"{username}_log_{safe_date}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROGRESS_BYTES,
        label="file progress",
        required=False
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/logbook', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO logbook (id_mahasiswa, tanggal_bimbingan, topik_pembahasan, file_progress)
                VALUES (%s, %s, %s, %s)
            """, (user_id, tanggal_bimbingan, topik_pembahasan.strip(), filename))
            conn.commit()
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal menyimpan catatan logbook: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/logbook', status_code=303)
    finally:
        conn.close()

    flash(request, "Catatan logbook berhasil ditambahkan!", "success")
    return RedirectResponse(url='/mahasiswa/logbook', status_code=303)


@app.get('/mahasiswa/sidang', name='mahasiswa_sidang')
async def mahasiswa_sidang_get(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            cursor.execute("""
                SELECT COUNT(*) AS total_acc
                FROM logbook
                WHERE id_mahasiswa = %s AND status_acc = 'approved'
            """, (user_id,))
            acc_row = cursor.fetchone()
            acc_count = acc_row['total_acc'] if acc_row else 0

            cursor.execute("""
                SELECT ps.*, u_penguji.nama AS nama_penguji
                FROM pendaftaran_sidang ps
                LEFT JOIN users u_penguji ON ps.id_penguji = u_penguji.id
                WHERE ps.id_mahasiswa = %s
                ORDER BY ps.id_sidang DESC LIMIT 1
            """, (user_id,))
            data_sidang = cursor.fetchone()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_sidang.html',
        context={'user': user, 'sidang': data_sidang, 'acc_count': acc_count}
    )


@app.post('/mahasiswa/sidang')
async def mahasiswa_sidang_post(
    request: Request,
    file_laporan: UploadFile = File(None),
    file_transkrip: UploadFile = File(None),
    file_krs: UploadFile = File(None)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))

    saved_paths: list[str] = []
    uploads_spec = [
        (file_laporan, f"{username}_laporan", "File Laporan Final"),
        (file_transkrip, f"{username}_transkrip", "File Transkrip Nilai"),
        (file_krs, f"{username}_krs", "File KRS"),
    ]
    saved_names: dict[str, str] = {}

    for upload_obj, prefix, label in uploads_spec:
        fname, fpath, err = await save_validated_upload(
            upload=upload_obj,
            target_dir=UPLOAD_SIDANG,
            prefix=prefix,
            allowed_exts=ALLOWED_PDF_EXTENSIONS,
            max_bytes=MAX_SIDANG_BYTES,
            label=label,
            required=True
        )
        if err:
            for p in saved_paths:
                safe_remove_file(p)
            flash(request, err, "danger")
            return RedirectResponse(url='/mahasiswa/sidang', status_code=303)
        saved_names[prefix] = fname
        if fpath:
            saved_paths.append(fpath)

    fn_laporan = saved_names[f"{username}_laporan"]
    fn_transkrip = saved_names[f"{username}_transkrip"]
    fn_krs = saved_names[f"{username}_krs"]

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id_sidang FROM pendaftaran_sidang WHERE id_mahasiswa = %s LIMIT 1", (user_id,))
            cek_sidang = cursor.fetchone()

            if cek_sidang:
                cursor.execute("""
                    UPDATE pendaftaran_sidang
                    SET file_laporan_final=%s, file_transkrip=%s, file_krs=%s,
                        status_verifikasi='pending', catatan_admin=NULL
                    WHERE id_mahasiswa=%s
                """, (fn_laporan, fn_transkrip, fn_krs, user_id))
            else:
                cursor.execute("""
                    INSERT INTO pendaftaran_sidang (id_mahasiswa, file_laporan_final, file_transkrip, file_krs)
                    VALUES (%s, %s, %s, %s)
                """, (user_id, fn_laporan, fn_transkrip, fn_krs))
            conn.commit()
    except Exception as e:
        conn.rollback()
        for p in saved_paths:
            safe_remove_file(p)
        flash(request, f"Gagal menyimpan berkas pendaftaran sidang: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/sidang', status_code=303)
    finally:
        conn.close()

    flash(request, "Berkas pendaftaran sidang berhasil dikirim!", "success")
    return RedirectResponse(url='/mahasiswa/sidang', status_code=303)


# --- MODUL TUGAS AKHIR (TA) MAHASISWA ---

@app.get('/mahasiswa/ta/pengajuan', name='mahasiswa_ta_pengajuan')
async def mahasiswa_ta_pengajuan_get(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if not cek_sudah_lulus_kp(cursor, user_id):
                flash(request, "Anda belum dapat mengakses Modul Tugas Akhir. Silakan selesaikan dan lulus Sidang Kerja Praktek (KP) terlebih dahulu.", "danger")
                return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)

            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()
            cursor.execute("""
                SELECT p.*, d1.nama AS nama_p1, d2.nama AS nama_p2, d3.nama AS nama_p3
                FROM pengajuan_ta p
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id
                LEFT JOIN users d3 ON p.id_dosen_p3 = d3.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan = cursor.fetchone()

            cursor.execute("""
                SELECT u.id, u.nama, d.max_kuota_ta, d.kuota_terpakai_ta
                FROM users u
                JOIN dosen d ON u.id = d.id_dosen
                WHERE d.kuota_terpakai_ta < d.max_kuota_ta
                ORDER BY u.nama ASC
            """)
            daftar_dosen = cursor.fetchall()
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_ta_pengajuan.html',
        context={
            'user': user,
            'pengajuan': pengajuan,
            'daftar_dosen': daftar_dosen,
            'logbook_stat': sidebar_ctx.get('logbook_stat'),
            'sidang': sidebar_ctx.get('sidang'),
        }
    )


@app.post('/mahasiswa/ta/pengajuan')
async def mahasiswa_ta_pengajuan_post(
    request: Request,
    id_dosen_p1: int = Form(...),
    id_dosen_p2: int = Form(...),
    id_dosen_p3: int | None = Form(None),
    judul_ta: str = Form(...),
    topik_ta: str = Form(...),
    file_proposal_ta: UploadFile = File(...)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))

    if id_dosen_p1 == id_dosen_p2:
        flash(request, "Pembimbing 1 (Utama) dan Pembimbing 2 (Pendamping) tidak boleh dosen yang sama!", "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    filename, file_path, err = await save_validated_upload(
        upload=file_proposal_ta,
        target_dir=UPLOAD_FOLDER,
        prefix=f"{username}_proposal_ta",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="file proposal TA",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if not cek_sudah_lulus_kp(cursor, user_id):
                safe_remove_file(file_path)
                flash(request, "Anda belum lulus Sidang Kerja Praktek (KP).", "danger")
                return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)

            cursor.execute("""
                SELECT id_pengajuan FROM pengajuan_ta
                WHERE id_mahasiswa = %s AND status_ta != 'ditolak' AND status_final != 'rejected'
                LIMIT 1
            """, (user_id,))
            if cursor.fetchone():
                safe_remove_file(file_path)
                flash(request, "Anda sudah memiliki pengajuan Tugas Akhir yang sedang diproses atau disetujui.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            # Validasi kuota TA Pembimbing 1 & Pembimbing 2
            cursor.execute("""
                SELECT id_dosen, max_kuota_ta, kuota_terpakai_ta
                FROM dosen WHERE id_dosen IN (%s, %s)
            """, (id_dosen_p1, id_dosen_p2))
            dosen_map = {int(r['id_dosen']): r for r in cursor.fetchall()}
            if int(id_dosen_p1) not in dosen_map or int(id_dosen_p2) not in dosen_map:
                safe_remove_file(file_path)
                flash(request, "Dosen Pembimbing 1 atau Pembimbing 2 tidak valid.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            if (int(dosen_map[int(id_dosen_p1)]['kuota_terpakai_ta']) >= int(dosen_map[int(id_dosen_p1)]['max_kuota_ta']) or
                    int(dosen_map[int(id_dosen_p2)]['kuota_terpakai_ta']) >= int(dosen_map[int(id_dosen_p2)]['max_kuota_ta'])):
                safe_remove_file(file_path)
                flash(request, "Kuota bimbingan TA salah satu pembimbing yang dipilih sudah penuh.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            # Fallback id_dosen_p3 ke id_dosen_p2 agar FK pengajuan_ta_ibfk_4 tetap terpenuhi
            dosen_p3_db = id_dosen_p3 if (id_dosen_p3 and id_dosen_p3 in dosen_map) else id_dosen_p2

            cursor.execute("""
                INSERT INTO pengajuan_ta
                (id_mahasiswa, id_dosen_p1, id_dosen_p2, id_dosen_p3, judul_ta, topik_ta, file_proposal_ta,
                 pilihan_aktif, status_p1, status_p2, status_p3, status_final, status_ta)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'pending', 'pending', 'pending', 'pending', 'pending_plotting')
            """, (user_id, id_dosen_p1, id_dosen_p2, dosen_p3_db, judul_ta.strip(), topik_ta.strip(), filename))
            conn.commit()
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal mengirim pengajuan TA: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)
    finally:
        conn.close()

    flash(request, "Pengajuan judul & Pembimbing 1/2 Tugas Akhir berhasil dikirim!", "success")
    return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)


@app.get('/mahasiswa/ta/reset_pengajuan', name='mahasiswa_ta_reset_pengajuan')
async def mahasiswa_ta_reset_pengajuan(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "DELETE FROM pengajuan_ta WHERE id_mahasiswa = %s AND (status_final = 'rejected' OR status_ta = 'ditolak')",
                (user_id,)
            )
            conn.commit()
    finally:
        conn.close()

    flash(request, "Silakan ajukan kembali judul & pembimbing TA yang baru.", "info")
    return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)


@app.get('/mahasiswa/ta/logbook', name='mahasiswa_ta_logbook')
async def mahasiswa_ta_logbook_get(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if not cek_sudah_lulus_kp(cursor, user_id):
                flash(request, "Anda belum dapat mengakses Logbook Tugas Akhir sebelum menyelesaikan Sidang Kerja Praktek (KP).", "danger")
                return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)

            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            cursor.execute("""
                SELECT p.*, d1.nama AS nama_p1, d2.nama AS nama_p2
                FROM pengajuan_ta p
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan_ta = cursor.fetchone()

            ta_stats = None
            if pengajuan_ta:
                ta_stats = get_ta_logbook_stats(
                    cursor, pengajuan_ta['id_pengajuan'], pengajuan_ta['id_dosen_p1'], pengajuan_ta['id_dosen_p2']
                )

            cursor.execute("""
                SELECT l.*, u.nama AS nama_dosen_tujuan
                FROM logbook_ta l
                LEFT JOIN users u ON l.id_dosen_tujuan = u.id
                WHERE l.id_mahasiswa = %s
                ORDER BY l.tanggal_bimbingan DESC, l.id_logbook DESC
            """, (user_id,))
            logbook_list = cursor.fetchall()
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_ta_logbook.html',
        context={
            'user': user,
            'pengajuan_ta': pengajuan_ta,
            'ta_stats': ta_stats,
            'logbook': logbook_list,
            'min_sempro': MIN_BIMBINGAN_SEMPRO,
            'min_sidang': MIN_BIMBINGAN_SIDANG,
            'logbook_stat': sidebar_ctx.get('logbook_stat'),
            'sidang': sidebar_ctx.get('sidang'),
        }
    )


@app.post('/mahasiswa/ta/logbook')
async def mahasiswa_ta_logbook_post(
    request: Request,
    tanggal_bimbingan: str = Form(...),
    topik_pembahasan: str = Form(...),
    id_dosen_tujuan: int | None = Form(None),
    tahap: str | None = Form(None),
    file_progress: UploadFile = File(None)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))
    safe_date = secure_filename(tanggal_bimbingan) or "tanggal"

    filename, file_path, err = await save_validated_upload(
        upload=file_progress,
        target_dir=UPLOAD_LOGBOOK,
        prefix=f"{username}_log_ta_{safe_date}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROGRESS_BYTES,
        label="file progress TA",
        required=False
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if not cek_sudah_lulus_kp(cursor, user_id):
                safe_remove_file(file_path)
                flash(request, "Anda belum lulus Sidang Kerja Praktek (KP).", "danger")
                return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)

            cursor.execute("""
                SELECT * FROM pengajuan_ta
                WHERE id_mahasiswa = %s AND status_ta NOT IN ('pending_plotting', 'ditolak', 'lulus')
                ORDER BY id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()
            if not ta:
                safe_remove_file(file_path)
                flash(request, "Pengajuan TA Anda belum disetujui Pembimbing 1 & 2.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

            valid_pembimbing = {int(ta['id_dosen_p1'])}
            if ta['id_dosen_p2']:
                valid_pembimbing.add(int(ta['id_dosen_p2']))

            target_dosen = int(id_dosen_tujuan) if id_dosen_tujuan else int(ta['id_dosen_p1'])
            if target_dosen not in valid_pembimbing:
                safe_remove_file(file_path)
                flash(request, "Dosen tujuan bimbingan harus Pembimbing 1 atau Pembimbing 2 Anda.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

            default_tahap = 'akhir' if ta['status_ta'] in ('bimbingan_akhir', 'siap_sidang') else 'proposal'
            tahap_val = tahap if tahap in ('proposal', 'akhir') else default_tahap

            cursor.execute("""
                INSERT INTO logbook_ta
                (id_pengajuan_ta, id_mahasiswa, id_dosen_tujuan, tahap, tanggal_bimbingan, topik_pembahasan, file_progress, status_acc)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
            """, (ta['id_pengajuan'], user_id, target_dosen, tahap_val, tanggal_bimbingan, topik_pembahasan.strip(), filename))
            conn.commit()
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal mengirim catatan bimbingan TA: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)
    finally:
        conn.close()

    flash(request, "Catatan bimbingan TA berhasil dikirim ke dosen pembimbing tujuan!", "success")
    return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)


@app.get('/mahasiswa/ta/sidang', name='mahasiswa_ta_sidang')
async def mahasiswa_ta_sidang_get(request: Request):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if not cek_sudah_lulus_kp(cursor, user_id):
                flash(request, "Selesaikan Sidang KP terlebih dahulu.", "danger")
                return RedirectResponse(url='/dashboard/mahasiswa', status_code=303)

            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            cursor.execute("""
                SELECT p.*, d1.nama AS nama_p1, d2.nama AS nama_p2
                FROM pengajuan_ta p
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan_ta = cursor.fetchone()

            ta_stats = None
            daftar_sidang_ta = []
            penilaian_map: dict[int, list] = {}
            if pengajuan_ta:
                ta_stats = get_ta_logbook_stats(
                    cursor, pengajuan_ta['id_pengajuan'], pengajuan_ta['id_dosen_p1'], pengajuan_ta['id_dosen_p2']
                )
                cursor.execute("""
                    SELECT * FROM sidang_ta
                    WHERE id_pengajuan_ta = %s
                    ORDER BY id_sidang_ta ASC
                """, (pengajuan_ta['id_pengajuan'],))
                daftar_sidang_ta = cursor.fetchall()

                for s in daftar_sidang_ta:
                    cursor.execute("""
                        SELECT pn.*, u.nama AS nama_dosen
                        FROM penilaian_sidang_ta pn
                        JOIN users u ON pn.id_dosen = u.id
                        WHERE pn.id_sidang_ta = %s
                        ORDER BY FIELD(pn.peran, 'pembimbing_1', 'pembimbing_2', 'penguji_1', 'penguji_2')
                    """, (s['id_sidang_ta'],))
                    penilaian_map[s['id_sidang_ta']] = cursor.fetchall()

            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_ta_sidang.html',
        context={
            'user': user,
            'pengajuan_ta': pengajuan_ta,
            'ta_stats': ta_stats,
            'daftar_sidang_ta': daftar_sidang_ta,
            'penilaian_map': penilaian_map,
            'logbook_stat': sidebar_ctx.get('logbook_stat'),
            'sidang': sidebar_ctx.get('sidang'),
        }
    )


@app.post('/mahasiswa/ta/sidang', name='mahasiswa_ta_sidang_post')
async def mahasiswa_ta_sidang_post(
    request: Request,
    jenis_sidang: str = Form(...),  # 'sempro' atau 'akhir'
    file_naskah: UploadFile = File(...),
    file_turnitin: UploadFile = File(None),
    file_bebas_pustaka: UploadFile = File(None)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    if jenis_sidang not in ('sempro', 'akhir'):
        flash(request, "Jenis sidang TA tidak valid.", "danger")
        return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))

    saved_paths: list[str] = []
    fn_naskah, fp_naskah, err = await save_validated_upload(
        upload=file_naskah,
        target_dir=UPLOAD_SIDANG,
        prefix=f"{username}_ta_{jenis_sidang}_naskah",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_SIDANG_BYTES,
        label="File Naskah TA",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)
    if fp_naskah:
        saved_paths.append(fp_naskah)

    fn_turnitin = None
    fn_pustaka = None
    if jenis_sidang == 'akhir':
        fn_turnitin, fp_turnitin, err_t = await save_validated_upload(
            upload=file_turnitin,
            target_dir=UPLOAD_SIDANG,
            prefix=f"{username}_ta_turnitin",
            allowed_exts=ALLOWED_PDF_EXTENSIONS,
            max_bytes=MAX_SIDANG_BYTES,
            label="Bukti Cek Turnitin",
            required=True
        )
        if err_t:
            for p in saved_paths:
                safe_remove_file(p)
            flash(request, err_t, "danger")
            return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)
        if fp_turnitin:
            saved_paths.append(fp_turnitin)

        fn_pustaka, fp_pustaka, err_p = await save_validated_upload(
            upload=file_bebas_pustaka,
            target_dir=UPLOAD_SIDANG,
            prefix=f"{username}_ta_bebas_pustaka",
            allowed_exts=ALLOWED_PDF_EXTENSIONS,
            max_bytes=MAX_SIDANG_BYTES,
            label="Surat Bebas Pustaka / Administrasi",
            required=True
        )
        if err_p:
            for p in saved_paths:
                safe_remove_file(p)
            flash(request, err_p, "danger")
            return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)
        if fp_pustaka:
            saved_paths.append(fp_pustaka)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT * FROM pengajuan_ta
                WHERE id_mahasiswa = %s
                ORDER BY id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()
            if not ta:
                for p in saved_paths:
                    safe_remove_file(p)
                flash(request, "Data pengajuan TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            expected_status = 'siap_sempro' if jenis_sidang == 'sempro' else 'siap_sidang'
            if ta['status_ta'] != expected_status:
                for p in saved_paths:
                    safe_remove_file(p)
                flash(request, f"Syarat bimbingan & ACC pembimbing untuk {jenis_sidang.upper()} belum terpenuhi.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

            cursor.execute("""
                SELECT id_sidang_ta FROM sidang_ta
                WHERE id_pengajuan_ta = %s AND jenis_sidang = %s AND hasil_sidang != 'mengulang'
                LIMIT 1
            """, (ta['id_pengajuan'], jenis_sidang))
            existing = cursor.fetchone()

            if existing:
                cursor.execute("""
                    UPDATE sidang_ta
                    SET file_naskah = %s, file_turnitin = %s, file_bebas_pustaka = %s,
                        status_verifikasi = 'pending', catatan_admin = NULL
                    WHERE id_sidang_ta = %s
                """, (fn_naskah, fn_turnitin, fn_pustaka, existing['id_sidang_ta']))
            else:
                cursor.execute("""
                    INSERT INTO sidang_ta
                    (id_pengajuan_ta, id_mahasiswa, jenis_sidang, file_naskah, file_turnitin, file_bebas_pustaka)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, (ta['id_pengajuan'], user_id, jenis_sidang, fn_naskah, fn_turnitin, fn_pustaka))
            conn.commit()
    except Exception as e:
        conn.rollback()
        for p in saved_paths:
            safe_remove_file(p)
        flash(request, f"Gagal mendaftar sidang TA: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)
    finally:
        conn.close()

    flash(request, f"Pendaftaran {jenis_sidang.upper()} TA berhasil dikirim dan menunggu verifikasi Admin!", "success")
    return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)


@app.post('/mahasiswa/ta/revisi', name='mahasiswa_ta_revisi_post')
async def mahasiswa_ta_revisi_post(
    request: Request,
    id_sidang_ta: int = Form(...),
    file_revisi_final: UploadFile = File(...)
):
    redir = require_role(request, ('mahasiswa',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    username = str(request.session.get('username', user_id))

    fn_rev, fp_rev, err = await save_validated_upload(
        upload=file_revisi_final,
        target_dir=UPLOAD_SIDANG,
        prefix=f"{username}_ta_revisi_final",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_SIDANG_BYTES,
        label="Naskah Revisi Final",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id_sidang_ta FROM sidang_ta WHERE id_sidang_ta = %s AND id_mahasiswa = %s",
                (id_sidang_ta, user_id)
            )
            if not cursor.fetchone():
                safe_remove_file(fp_rev)
                flash(request, "Data sidang TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)

            cursor.execute(
                "UPDATE sidang_ta SET file_revisi_final = %s WHERE id_sidang_ta = %s",
                (fn_rev, id_sidang_ta)
            )
            conn.commit()
    except Exception as e:
        conn.rollback()
        safe_remove_file(fp_rev)
        flash(request, f"Gagal mengunggah naskah revisi: {e}", "danger")
        return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)
    finally:
        conn.close()

    flash(request, "Naskah revisi pasca-sidang berhasil diunggah! Menunggu ACC dari penguji.", "success")
    return RedirectResponse(url='/mahasiswa/ta/sidang', status_code=303)


# --- DASHBOARD & FITUR DOSEN ---

@app.get('/dashboard/dosen', name='dashboard_dosen')
async def dashboard_dosen(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (user_id,))
            data_dosen = cursor.fetchone()
            if not data_dosen:
                cursor.execute(
                    "INSERT INTO dosen (id_dosen, max_kuota, kuota_terpakai, max_kuota_ta, kuota_terpakai_ta) VALUES (%s, 2, 0, 4, 0)",
                    (user_id,)
                )
                conn.commit()
                data_dosen = {'id_dosen': user_id, 'max_kuota': 2, 'kuota_terpakai': 0, 'max_kuota_ta': 4, 'kuota_terpakai_ta': 0}

            cursor.execute("""
                SELECT p.*, u.nama AS nama_mahasiswa, u.username AS npm
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                WHERE p.status_final = 'waiting' AND (
                    (p.pilihan_aktif = 1 AND p.id_dosen_p1 = %s AND p.status_p1 = 'pending')
                    OR (p.pilihan_aktif = 2 AND p.id_dosen_p2 = %s AND p.status_p2 = 'pending')
                    OR (p.pilihan_aktif = 3 AND p.id_dosen_p3 = %s AND p.status_p3 = 'pending')
                )
            """, (user_id, user_id, user_id))
            pengajuan_masuk = cursor.fetchall()

            cursor.execute("""
                SELECT p.*, u.nama AS nama_mahasiswa, u.username AS npm
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                WHERE (p.id_dosen_p1 = %s AND p.status_p1 = 'accepted')
                   OR (p.id_dosen_p2 = %s AND p.status_p2 = 'accepted')
                   OR (p.id_dosen_p3 = %s AND p.status_p3 = 'accepted')
            """, (user_id, user_id, user_id))
            mahasiswa_bimbingan = cursor.fetchall()

            # Hitung pengajuan TA yang masih butuh persetujuan dosen ini (baik sebagai P1 maupun P2)
            cursor.execute("""
                SELECT COUNT(*) AS total FROM pengajuan_ta
                WHERE status_ta = 'pending_plotting' AND (
                    (id_dosen_p1 = %s AND status_p1 = 'pending')
                    OR (id_dosen_p2 = %s AND status_p2 = 'pending')
                )
            """, (user_id, user_id))
            pengajuan_ta_pending_count = int(cursor.fetchone()['total'])

            # Hitung mahasiswa bimbingan TA aktif yang dibimbing dosen ini
            cursor.execute("""
                SELECT COUNT(*) AS total FROM pengajuan_ta
                WHERE status_ta NOT IN ('pending_plotting', 'ditolak')
                  AND (id_dosen_p1 = %s OR id_dosen_p2 = %s)
            """, (user_id, user_id))
            stat_ta = int(cursor.fetchone()['total'])

            # Jadwal menguji KP yang belum dinilai
            cursor.execute("""
                SELECT COUNT(*) AS total FROM pendaftaran_sidang
                WHERE id_penguji = %s AND (nilai_akhir IS NULL OR TRIM(nilai_akhir) = '')
            """, (user_id,))
            stat_sidang_kp = int(cursor.fetchone()['total'])

            # Jadwal menguji/membimbing sidang TA yang belum selesai nilai/ACC revisi
            cursor.execute("""
                SELECT COUNT(*) AS total FROM penilaian_sidang_ta pn
                JOIN sidang_ta st ON pn.id_sidang_ta = st.id_sidang_ta
                WHERE pn.id_dosen = %s AND st.status_verifikasi = 'verified'
                  AND (pn.nilai_total IS NULL OR pn.acc_revisi = 0)
            """, (user_id,))
            stat_sidang_ta = int(cursor.fetchone()['total'])
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dashboard_dosen.html',
        context={
            'user': user_info,
            'dosen': data_dosen,
            'pengajuan': pengajuan_masuk,
            'bimbingan': mahasiswa_bimbingan,
            'pengajuan_ta_pending_count': pengajuan_ta_pending_count,
            'stat_ta': stat_ta,
            'stat_sidang': stat_sidang_kp + stat_sidang_ta,
            'stat_sidang_kp': stat_sidang_kp,
            'stat_sidang_ta': stat_sidang_ta,
        }
    )


@app.get('/dosen/pengajuan/{id_pengajuan}/{aksi}', name='dosen_aksi_pengajuan')
async def dosen_aksi_pengajuan(request: Request, id_pengajuan: int, aksi: str):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    if aksi not in ('terima', 'tolak'):
        flash(request, "Aksi tidak dikenali.", "danger")
        return RedirectResponse(url='/dashboard/dosen', status_code=303)

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s FOR UPDATE", (user_id,))
            data_dosen = cursor.fetchone()

            cursor.execute("SELECT * FROM pengajuan_pembimbing WHERE id_pengajuan = %s FOR UPDATE", (id_pengajuan,))
            pengajuan = cursor.fetchone()

            if not pengajuan or not data_dosen:
                flash(request, "Data pengajuan atau profil dosen tidak ditemukan!", "danger")
                return RedirectResponse(url='/dashboard/dosen', status_code=303)

            if pengajuan['status_final'] == 'accepted':
                flash(request, "Pengajuan ini sudah disetujui sebelumnya.", "info")
                return RedirectResponse(url='/dashboard/dosen', status_code=303)

            aktif = int(pengajuan.get('pilihan_aktif') or 1)
            is_active_turn = (
                (aktif == 1 and int(pengajuan['id_dosen_p1']) == user_id and pengajuan['status_p1'] == 'pending') or
                (aktif == 2 and int(pengajuan['id_dosen_p2']) == user_id and pengajuan['status_p2'] == 'pending') or
                (aktif == 3 and int(pengajuan['id_dosen_p3']) == user_id and pengajuan['status_p3'] == 'pending')
            )

            if not is_active_turn:
                flash(request, "Pengajuan ini bukan giliran Anda untuk diproses saat ini.", "warning")
                return RedirectResponse(url='/dashboard/dosen', status_code=303)

            if aksi == 'terima':
                if int(data_dosen['kuota_terpakai']) >= int(data_dosen['max_kuota']):
                    flash(request, "Gagal menerima! Kuota bimbingan KP Anda sudah penuh.", "danger")
                else:
                    cursor.execute("UPDATE dosen SET kuota_terpakai = kuota_terpakai + 1 WHERE id_dosen = %s", (user_id,))
                    if aktif == 1:
                        cursor.execute("UPDATE pengajuan_pembimbing SET status_p1 = 'accepted', status_final = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))
                    elif aktif == 2:
                        cursor.execute("UPDATE pengajuan_pembimbing SET status_p2 = 'accepted', status_final = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))
                    elif aktif == 3:
                        cursor.execute("UPDATE pengajuan_pembimbing SET status_p3 = 'accepted', status_final = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))
                    conn.commit()
                    flash(request, "Pengajuan bimbingan KP berhasil disetujui!", "success")

            elif aksi == 'tolak':
                if aktif == 1:
                    cursor.execute("""
                        UPDATE pengajuan_pembimbing
                        SET status_p1 = 'rejected', pilihan_aktif = 2, status_p2 = 'pending'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    conn.commit()
                    flash(request, "Pengajuan ditolak dan diteruskan ke Dosen Pilihan ke-2.", "warning")
                elif aktif == 2:
                    cursor.execute("""
                        UPDATE pengajuan_pembimbing
                        SET status_p2 = 'rejected', pilihan_aktif = 3, status_p3 = 'pending'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    conn.commit()
                    flash(request, "Pengajuan ditolak dan diteruskan ke Dosen Pilihan ke-3.", "warning")
                elif aktif == 3:
                    cursor.execute("""
                        UPDATE pengajuan_pembimbing
                        SET status_p3 = 'rejected', status_final = 'rejected'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    conn.commit()
                    flash(request, "Pengajuan ditolak oleh seluruh pilihan dosen.", "danger")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memproses pengajuan: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/dosen', status_code=303)


@app.get('/dosen/logbook', name='dosen_logbook')
async def dosen_logbook(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (user_id,))
            data_dosen = cursor.fetchone()

            cursor.execute("""
                SELECT DISTINCT l.*, u.nama AS nama_mahasiswa, u.username AS npm
                FROM logbook l
                JOIN users u ON l.id_mahasiswa = u.id
                JOIN pengajuan_pembimbing p ON l.id_mahasiswa = p.id_mahasiswa
                WHERE (p.id_dosen_p1 = %s AND p.status_p1 = 'accepted')
                   OR (p.id_dosen_p2 = %s AND p.status_p2 = 'accepted')
                   OR (p.id_dosen_p3 = %s AND p.status_p3 = 'accepted')
                ORDER BY l.created_at DESC, l.id_logbook DESC
            """, (user_id, user_id, user_id))
            daftar_logbook = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_logbook.html',
        context={'logbook': daftar_logbook, 'user': user_info, 'dosen': data_dosen}
    )


async def _proses_validasi_logbook_kp(request: Request, user_id: int, id_logbook: int, status_val: str):
    if status_val not in ('approved', 'rejected'):
        flash(request, "Status validasi logbook tidak valid.", "danger")
        return RedirectResponse(url='/dosen/logbook', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT l.id_logbook
                FROM logbook l
                JOIN pengajuan_pembimbing p ON l.id_mahasiswa = p.id_mahasiswa
                WHERE l.id_logbook = %s
                  AND (
                    (p.id_dosen_p1 = %s AND p.status_p1 = 'accepted')
                    OR (p.id_dosen_p2 = %s AND p.status_p2 = 'accepted')
                    OR (p.id_dosen_p3 = %s AND p.status_p3 = 'accepted')
                  )
                LIMIT 1
            """, (id_logbook, user_id, user_id, user_id))
            if not cursor.fetchone():
                flash(request, "Logbook tidak ditemukan atau bukan mahasiswa bimbingan Anda.", "danger")
                return RedirectResponse(url='/dosen/logbook', status_code=303)

            cursor.execute("UPDATE logbook SET status_acc = %s WHERE id_logbook = %s", (status_val, id_logbook))
            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui status logbook: {e}", "danger")
        return RedirectResponse(url='/dosen/logbook', status_code=303)
    finally:
        conn.close()

    label_status = "Disetujui" if status_val == 'approved' else "Ditolak"
    flash(request, f"Status logbook berhasil diubah menjadi {label_status}.", "success")
    return RedirectResponse(url='/dosen/logbook', status_code=303)


@app.post('/dosen/logbook/validasi', name='dosen_validasi_logbook_post')
async def dosen_validasi_logbook_post(
    request: Request,
    id_logbook: int = Form(...),
    status: str = Form(...)
):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir
    return await _proses_validasi_logbook_kp(request, int(request.session['user_id']), id_logbook, status)


@app.get('/dosen/logbook/{id_logbook}/{aksi}', name='dosen_aksi_logbook')
async def dosen_aksi_logbook(request: Request, id_logbook: int, aksi: str):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir
    status_val = 'approved' if aksi == 'acc' else ('rejected' if aksi == 'tolak' else aksi)
    return await _proses_validasi_logbook_kp(request, int(request.session['user_id']), id_logbook, status_val)


@app.get('/dosen/jadwal_menguji', name='dosen_jadwal_menguji')
async def dosen_jadwal_menguji_get(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT ps.*, u.nama AS nama_mahasiswa, u.username AS npm, p.judul_kp
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                LEFT JOIN pengajuan_pembimbing p ON ps.id_mahasiswa = p.id_mahasiswa
                WHERE ps.id_penguji = %s AND ps.status_verifikasi = 'verified'
                ORDER BY ps.tanggal_sidang ASC, ps.waktu_sidang ASC
            """, (user_id,))
            jadwal_menguji = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_jadwal_menguji.html',
        context={'user': user_info, 'jadwal': jadwal_menguji}
    )


@app.post('/dosen/jadwal_menguji', name='dosen_jadwal_menguji_post')
async def dosen_jadwal_menguji_post(
    request: Request,
    id_sidang: int = Form(...),
    nilai_akhir: str = Form(...),
    catatan_revisi: str = Form("")
):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    clean_nilai = nilai_akhir.strip()[:2]
    if not clean_nilai:
        flash(request, "Nilai akhir wajib diisi.", "danger")
        return RedirectResponse(url='/dosen/jadwal_menguji', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE pendaftaran_sidang
                SET nilai_akhir = %s, catatan_revisi = %s
                WHERE id_sidang = %s AND id_penguji = %s
            """, (clean_nilai, catatan_revisi.strip(), id_sidang, user_id))
            conn.commit()

            if cursor.rowcount > 0:
                flash(request, "Nilai dan catatan revisi berhasil disimpan!", "success")
            else:
                flash(request, "Gagal meng-update nilai. Data sidang tidak ditemukan atau bukan jadwal menguji Anda.", "danger")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan nilai: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/jadwal_menguji', status_code=303)


# --- MODUL TUGAS AKHIR (TA) DOSEN ---

@app.get('/dosen/ta', name='dosen_ta')
async def dosen_ta(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (user_id,))
            data_dosen = cursor.fetchone()

            cursor.execute("""
                SELECT p.*, m.nama AS nama_mahasiswa, m.username AS npm,
                       d1.nama AS nama_p1, d2.nama AS nama_p2
                FROM pengajuan_ta p
                JOIN users m ON p.id_mahasiswa = m.id
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id
                WHERE p.id_dosen_p1 = %s OR p.id_dosen_p2 = %s
                ORDER BY p.id_pengajuan DESC
            """, (user_id, user_id))
            pengajuan_ta = cursor.fetchall()

            for p in pengajuan_ta:
                if int(p['id_dosen_p1']) == user_id:
                    p['peran_dosen_ini'] = 'Pembimbing 1'
                    p['status_dosen_ini'] = p['status_p1']
                    p['acc_sempro_ini'] = p['acc_sempro_p1']
                    p['acc_sidang_ini'] = p['acc_sidang_p1']
                else:
                    p['peran_dosen_ini'] = 'Pembimbing 2'
                    p['status_dosen_ini'] = p['status_p2'] or 'pending'
                    p['acc_sempro_ini'] = p['acc_sempro_p2']
                    p['acc_sidang_ini'] = p['acc_sidang_p2']

                p['logbook_stats'] = get_ta_logbook_stats(
                    cursor, p['id_pengajuan'], p['id_dosen_p1'], p['id_dosen_p2']
                )
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_ta.html',
        context={
            'pengajuan_ta': pengajuan_ta,
            'user_id': user_id,
            'user': user_info,
            'dosen': data_dosen,
            'min_sempro': MIN_BIMBINGAN_SEMPRO,
            'min_sidang': MIN_BIMBINGAN_SIDANG,
        }
    )


@app.get('/dosen/ta/{id_pengajuan}/{aksi}', name='dosen_aksi_ta_pengajuan')
async def dosen_aksi_ta_pengajuan(request: Request, id_pengajuan: int, aksi: str):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    if aksi not in ('terima', 'tolak'):
        flash(request, "Aksi tidak dikenali.", "danger")
        return RedirectResponse(url='/dosen/ta', status_code=303)

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s FOR UPDATE", (user_id,))
            data_dosen = cursor.fetchone()

            cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s FOR UPDATE", (id_pengajuan,))
            p = cursor.fetchone()

            if not p or not data_dosen:
                flash(request, "Data pengajuan TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            is_p1 = int(p['id_dosen_p1']) == user_id
            is_p2 = bool(p['id_dosen_p2']) and int(p['id_dosen_p2']) == user_id

            if not is_p1 and not is_p2:
                flash(request, "Anda bukan pembimbing yang diajukan pada TA ini.", "warning")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            if p['status_ta'] != 'pending_plotting':
                flash(request, "Status pengajuan TA ini sudah difinalisasi.", "info")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            current_slot_status = p['status_p1'] if is_p1 else (p['status_p2'] or 'pending')
            if current_slot_status != 'pending':
                flash(request, "Anda sudah memberikan keputusan pada pengajuan TA ini.", "info")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            if aksi == 'terima':
                if int(data_dosen['kuota_terpakai_ta']) >= int(data_dosen['max_kuota_ta']):
                    flash(request, "Gagal menerima! Kuota bimbingan TA Anda sudah penuh.", "danger")
                    return RedirectResponse(url='/dosen/ta', status_code=303)

                cursor.execute("UPDATE dosen SET kuota_terpakai_ta = kuota_terpakai_ta + 1 WHERE id_dosen = %s", (user_id,))
                if is_p1:
                    cursor.execute("UPDATE pengajuan_ta SET status_p1 = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))
                    p1_acc = True
                    p2_acc = (not p['id_dosen_p2']) or (p['status_p2'] == 'accepted')
                else:
                    cursor.execute("UPDATE pengajuan_ta SET status_p2 = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))
                    p1_acc = (p['status_p1'] == 'accepted')
                    p2_acc = True

                if p1_acc and p2_acc:
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_final = 'accepted', status_ta = 'bimbingan_proposal'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    msg = "Pengajuan TA disetujui! Kedua pembimbing telah ACC, mahasiswa resmi masuk tahap Bimbingan Proposal."
                else:
                    msg = "Anda menyetujui sebagai pembimbing TA. Menunggu persetujuan dosen pembimbing pasangan."

                conn.commit()
                flash(request, msg, "success")

            else:
                # Jika ditolak oleh salah satu pembimbing, kembalikan kuota jika pembimbing lain sudah terlanjur ACC
                if is_p1:
                    if p['id_dosen_p2'] and p['status_p2'] == 'accepted':
                        cursor.execute("UPDATE dosen SET kuota_terpakai_ta = GREATEST(kuota_terpakai_ta - 1, 0) WHERE id_dosen = %s", (p['id_dosen_p2'],))
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_p1 = 'rejected', status_final = 'rejected', status_ta = 'ditolak'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                else:
                    if p['status_p1'] == 'accepted':
                        cursor.execute("UPDATE dosen SET kuota_terpakai_ta = GREATEST(kuota_terpakai_ta - 1, 0) WHERE id_dosen = %s", (p['id_dosen_p1'],))
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_p2 = 'rejected', status_final = 'rejected', status_ta = 'ditolak'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))

                conn.commit()
                flash(request, "Pengajuan Tugas Akhir ditolak.", "warning")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memproses pengajuan TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/ta', status_code=303)


@app.post('/dosen/ta/acc-tahap', name='dosen_ta_acc_tahap')
async def dosen_ta_acc_tahap(
    request: Request,
    id_pengajuan: int = Form(...),
    tahap_ujian: str = Form(...)  # 'sempro' atau 'akhir'
):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    if tahap_ujian not in ('sempro', 'akhir'):
        flash(request, "Tahap persetujuan TA tidak valid.", "danger")
        return RedirectResponse(url='/dosen/ta', status_code=303)

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s FOR UPDATE", (id_pengajuan,))
            ta = cursor.fetchone()
            if not ta:
                flash(request, "Data TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            is_p1 = int(ta['id_dosen_p1']) == user_id
            is_p2 = bool(ta['id_dosen_p2']) and int(ta['id_dosen_p2']) == user_id
            if not is_p1 and not is_p2:
                flash(request, "Anda bukan pembimbing mahasiswa ini.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            if tahap_ujian == 'sempro':
                col = 'acc_sempro_p1' if is_p1 else 'acc_sempro_p2'
            else:
                col = 'acc_sidang_p1' if is_p1 else 'acc_sidang_p2'

            cursor.execute(f"UPDATE pengajuan_ta SET {col} = 1 WHERE id_pengajuan = %s", (id_pengajuan,))
            sinkronisasi_status_ta(cursor, id_pengajuan)
            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memberikan ACC tahap ujian: {e}", "danger")
        return RedirectResponse(url='/dosen/ta', status_code=303)
    finally:
        conn.close()

    label = "Seminar Proposal" if tahap_ujian == 'sempro' else "Sidang Akhir"
    flash(request, f"Persetujuan maju {label} berhasil dicatat!", "success")
    return RedirectResponse(url='/dosen/ta', status_code=303)


@app.get('/dosen/ta/logbook', name='dosen_ta_logbook')
async def dosen_ta_logbook(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (user_id,))
            data_dosen = cursor.fetchone()

            cursor.execute("""
                SELECT DISTINCT l.*, m.nama AS nama_mahasiswa, m.username AS npm, p.judul_ta
                FROM logbook_ta l
                JOIN users m ON l.id_mahasiswa = m.id
                JOIN pengajuan_ta p ON l.id_pengajuan_ta = p.id_pengajuan
                WHERE l.id_dosen_tujuan = %s
                ORDER BY l.tanggal_bimbingan DESC, l.id_logbook DESC
            """, (user_id,))
            logbook_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_ta_logbook.html',
        context={'logbook': logbook_ta, 'user': user_info, 'dosen': data_dosen}
    )


async def _proses_validasi_logbook_ta(
    request: Request,
    user_id: int,
    id_logbook: int,
    status_val: str,
    catatan_dosen: str | None = None
):
    if status_val not in ('approved', 'rejected'):
        flash(request, "Status logbook TA tidak valid.", "danger")
        return RedirectResponse(url='/dosen/ta/logbook', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id_logbook, id_pengajuan_ta
                FROM logbook_ta
                WHERE id_logbook = %s AND id_dosen_tujuan = %s
                LIMIT 1
            """, (id_logbook, user_id))
            row = cursor.fetchone()
            if not row:
                flash(request, "Logbook TA tidak ditemukan atau bukan ditujukan untuk Anda.", "danger")
                return RedirectResponse(url='/dosen/ta/logbook', status_code=303)

            clean_catatan = catatan_dosen.strip() if catatan_dosen and catatan_dosen.strip() else None
            cursor.execute("""
                UPDATE logbook_ta
                SET status_acc = %s, catatan_dosen = COALESCE(%s, catatan_dosen)
                WHERE id_logbook = %s
            """, (status_val, clean_catatan, id_logbook))

            sinkronisasi_status_ta(cursor, row['id_pengajuan_ta'])
            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui status logbook TA: {e}", "danger")
        return RedirectResponse(url='/dosen/ta/logbook', status_code=303)
    finally:
        conn.close()

    label_status = "disetujui" if status_val == 'approved' else "ditolak"
    flash(request, f"Logbook TA berhasil {label_status}!", "success")
    return RedirectResponse(url='/dosen/ta/logbook', status_code=303)


@app.post('/dosen/ta/logbook/validasi', name='dosen_ta_logbook_validasi_post')
async def dosen_ta_logbook_validasi_post(
    request: Request,
    id_logbook: int = Form(...),
    status: str = Form(...),
    catatan_dosen: str = Form("")
):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir
    return await _proses_validasi_logbook_ta(request, int(request.session['user_id']), id_logbook, status, catatan_dosen)


@app.get('/dosen/ta/logbook/{id_logbook}/{aksi}', name='dosen_ta_logbook_aksi')
async def dosen_ta_logbook_aksi(request: Request, id_logbook: int, aksi: str):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    status_map = {'acc': 'approved', 'approved': 'approved', 'tolak': 'rejected', 'rejected': 'rejected'}
    status_val = status_map.get(aksi)
    if not status_val:
        flash(request, "Aksi logbook TA tidak valid.", "danger")
        return RedirectResponse(url='/dosen/ta/logbook', status_code=303)
    return await _proses_validasi_logbook_ta(request, int(request.session['user_id']), id_logbook, status_val)


@app.get('/dosen/ta/menguji', name='dosen_ta_menguji')
async def dosen_ta_menguji_get(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT pn.*, st.jenis_sidang, st.tanggal_sidang, st.waktu_sidang, st.ruangan,
                       st.file_naskah, st.file_revisi_final, st.hasil_sidang,
                       p.judul_ta, u.nama AS nama_mahasiswa, u.username AS npm
                FROM penilaian_sidang_ta pn
                JOIN sidang_ta st ON pn.id_sidang_ta = st.id_sidang_ta
                JOIN pengajuan_ta p ON st.id_pengajuan_ta = p.id_pengajuan
                JOIN users u ON st.id_mahasiswa = u.id
                WHERE pn.id_dosen = %s AND st.status_verifikasi = 'verified'
                ORDER BY st.tanggal_sidang ASC, st.waktu_sidang ASC
            """, (user_id,))
            jadwal_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_ta_menguji.html',
        context={'user': user_info, 'jadwal_ta': jadwal_ta}
    )


@app.post('/dosen/ta/menguji', name='dosen_ta_menguji_post')
async def dosen_ta_menguji_post(
    request: Request,
    id_nilai: int = Form(...),
    nilai_presentasi: float = Form(...),
    nilai_materi: float = Form(...),
    nilai_produk: float = Form(...),
    catatan_revisi: str = Form(""),
    acc_revisi: int = Form(0)
):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    for val in (nilai_presentasi, nilai_materi, nilai_produk):
        if val < 0 or val > 100:
            flash(request, "Rentang nilai komponen harus antara 0 hingga 100.", "danger")
            return RedirectResponse(url='/dosen/ta/menguji', status_code=303)

    # Pembobotan standar: 30% Presentasi + 40% Penguasaan Materi + 30% Produk/Penulisan
    nilai_total = round((0.30 * nilai_presentasi) + (0.40 * nilai_materi) + (0.30 * nilai_produk), 2)
    acc_flag = 1 if int(acc_revisi) == 1 else 0

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT pn.id_sidang_ta, st.id_pengajuan_ta, st.jenis_sidang
                FROM penilaian_sidang_ta pn
                JOIN sidang_ta st ON pn.id_sidang_ta = st.id_sidang_ta
                WHERE pn.id_nilai = %s AND pn.id_dosen = %s
                FOR UPDATE
            """, (id_nilai, user_id))
            meta = cursor.fetchone()
            if not meta:
                flash(request, "Data penilaian sidang TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta/menguji', status_code=303)

            cursor.execute("""
                UPDATE penilaian_sidang_ta
                SET nilai_presentasi = %s, nilai_materi = %s, nilai_produk = %s,
                    nilai_total = %s, catatan_revisi = %s, acc_revisi = %s
                WHERE id_nilai = %s AND id_dosen = %s
            """, (nilai_presentasi, nilai_materi, nilai_produk, nilai_total, catatan_revisi.strip(), acc_flag, id_nilai, user_id))

            # Cek apakah semua dosen tim penguji pada sidang ini sudah menilai & ACC revisi
            cursor.execute("""
                SELECT peran, nilai_total, acc_revisi
                FROM penilaian_sidang_ta
                WHERE id_sidang_ta = %s
            """, (meta['id_sidang_ta'],))
            semua_nilai = cursor.fetchall()

            semua_sudah_nilai = all(r['nilai_total'] is not None for r in semua_nilai)
            semua_acc_revisi = all(int(r['acc_revisi']) == 1 for r in semua_nilai)

            if semua_sudah_nilai:
                # Hitung rata-rata: 60% pembimbing + 40% penguji (atau rata-rata merata jika hanya satu kelompok)
                nilai_pembimbing = [float(r['nilai_total']) for r in semua_nilai if r['peran'] in ('pembimbing_1', 'pembimbing_2')]
                nilai_penguji = [float(r['nilai_total']) for r in semua_nilai if r['peran'] in ('penguji_1', 'penguji_2')]

                if nilai_pembimbing and nilai_penguji:
                    akhir_angka = round(0.60 * (sum(nilai_pembimbing) / len(nilai_pembimbing)) + 0.40 * (sum(nilai_penguji) / len(nilai_penguji)), 2)
                else:
                    semua_angka = [float(r['nilai_total']) for r in semua_nilai]
                    akhir_angka = round(sum(semua_angka) / len(semua_angka), 2)

                akhir_huruf = konversi_nilai_huruf(akhir_angka)

                if akhir_angka < 55:
                    cursor.execute("UPDATE sidang_ta SET hasil_sidang = 'mengulang' WHERE id_sidang_ta = %s", (meta['id_sidang_ta'],))
                    kembali_status = 'siap_sempro' if meta['jenis_sidang'] == 'sempro' else 'siap_sidang'
                    cursor.execute("UPDATE pengajuan_ta SET status_ta = %s WHERE id_pengajuan = %s", (kembali_status, meta['id_pengajuan_ta']))
                elif semua_acc_revisi:
                    cursor.execute("UPDATE sidang_ta SET hasil_sidang = 'lulus' WHERE id_sidang_ta = %s", (meta['id_sidang_ta'],))
                    if meta['jenis_sidang'] == 'sempro':
                        cursor.execute("UPDATE pengajuan_ta SET status_ta = 'bimbingan_akhir' WHERE id_pengajuan = %s", (meta['id_pengajuan_ta'],))
                    else:
                        cursor.execute("""
                            UPDATE pengajuan_ta
                            SET status_ta = 'lulus', nilai_akhir_angka = %s, nilai_akhir_huruf = %s
                            WHERE id_pengajuan = %s
                        """, (akhir_angka, akhir_huruf, meta['id_pengajuan_ta']))
                else:
                    cursor.execute("UPDATE sidang_ta SET hasil_sidang = 'lulus_revisi' WHERE id_sidang_ta = %s", (meta['id_sidang_ta'],))
                    if meta['jenis_sidang'] == 'akhir':
                        cursor.execute("""
                            UPDATE pengajuan_ta
                            SET status_ta = 'revisi_akhir', nilai_akhir_angka = %s, nilai_akhir_huruf = %s
                            WHERE id_pengajuan = %s
                        """, (akhir_angka, akhir_huruf, meta['id_pengajuan_ta']))

            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan penilaian sidang TA: {e}", "danger")
        return RedirectResponse(url='/dosen/ta/menguji', status_code=303)
    finally:
        conn.close()

    flash(request, f"Nilai sidang TA ({nilai_total}) dan status revisi berhasil disimpan!", "success")
    return RedirectResponse(url='/dosen/ta/menguji', status_code=303)


@app.get('/dosen/arsip', name='dosen_arsip')
async def dosen_arsip(request: Request):
    redir = require_role(request, ('dosen',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT DISTINCT p.id_pengajuan, u.nama AS nama_mahasiswa, u.username AS npm,
                       p.judul_kp, p.file_proposal, ps.nilai_akhir, ps.file_laporan_final
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                LEFT JOIN pendaftaran_sidang ps ON u.id = ps.id_mahasiswa
                WHERE (p.id_dosen_p1 = %s AND p.status_p1 = 'accepted')
                   OR (p.id_dosen_p2 = %s AND p.status_p2 = 'accepted')
                   OR (p.id_dosen_p3 = %s AND p.status_p3 = 'accepted')
                ORDER BY u.nama ASC
            """, (user_id, user_id, user_id))
            arsip_bimbingan = cursor.fetchall()

            cursor.execute("""
                SELECT p.id_pengajuan, u.nama AS nama_mahasiswa, u.username AS npm,
                       p.judul_ta, p.file_proposal_ta, p.status_ta,
                       p.nilai_akhir_angka, p.nilai_akhir_huruf,
                       IF(p.id_dosen_p1 = %s, 'Pembimbing 1', 'Pembimbing 2') AS peran
                FROM pengajuan_ta p
                JOIN users u ON p.id_mahasiswa = u.id
                WHERE (p.id_dosen_p1 = %s OR p.id_dosen_p2 = %s)
                  AND p.status_ta NOT IN ('pending_plotting', 'ditolak')
                ORDER BY u.nama ASC
            """, (user_id, user_id, user_id))
            arsip_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_arsip.html',
        context={'user': user_info, 'arsip': arsip_bimbingan, 'arsip_ta': arsip_ta}
    )


# --- DASHBOARD & FITUR ADMIN & KAPRODI ---
# --- HELPER OPERASIONAL ADMIN ---

def get_pengaturan_sistem(cursor) -> dict:
    try:
        cursor.execute("SELECT * FROM pengaturan_sistem WHERE id = 1 LIMIT 1")
        row = cursor.fetchone()
        if row:
            return row
    except Exception:
        pass
    return {
        'periode_akademik': '2026/2027 Ganjil',
        'nama_kaprodi': '',
        'nip_kaprodi': '',
        'gate_kp': 1,
        'gate_sidang_kp': 1,
        'gate_ta': 1,
        'maintenance_mode': 0,
    }


def catat_audit_log(cursor, request: Request, aksi: str):
    try:
        actor_id = request.session.get('user_id')
        actor_name = request.session.get('nama') or request.session.get('username') or 'Admin'
        cursor.execute(
            "INSERT INTO audit_log (id_actor, aktor, aksi) VALUES (%s, %s, %s)",
            (actor_id, actor_name, aksi[:250])
        )
    except Exception:
        pass


def cek_bentrok_jadwal_sidang(
    cursor,
    tanggal_sidang: str | None,
    waktu_sidang: str | None,
    ruangan: str | None,
    dosen_ids: list[int],
    exclude_kp_id: int | None = None,
    exclude_ta_id: int | None = None
) -> str | None:
    """Cek bentrok ruangan & jadwal menguji dosen lintas sidang KP dan TA."""
    if not tanggal_sidang or not waktu_sidang:
        return None

    clean_room = (ruangan or '').strip().lower()
    valid_dosen = [int(d) for d in dosen_ids if d]

    # 1. Cek bentrok di tabel pendaftaran_sidang (KP)
    sql_kp = """
        SELECT ps.id_sidang, ps.ruangan, ps.id_penguji, u.nama AS nama_mhs, d.nama AS nama_penguji
        FROM pendaftaran_sidang ps
        JOIN users u ON ps.id_mahasiswa = u.id
        LEFT JOIN users d ON ps.id_penguji = d.id
        WHERE ps.status_verifikasi = 'verified'
          AND ps.tanggal_sidang = %s
          AND ps.waktu_sidang = %s
    """
    params_kp: list = [tanggal_sidang, waktu_sidang]
    if exclude_kp_id:
        sql_kp += " AND ps.id_sidang != %s"
        params_kp.append(exclude_kp_id)

    cursor.execute(sql_kp, tuple(params_kp))
    for r in cursor.fetchall():
        if clean_room and (r.get('ruangan') or '').strip().lower() == clean_room:
            return f"Bentrok ruangan '{ruangan}' dengan Sidang KP {r['nama_mhs']} pada tanggal & jam tersebut!"
        if r.get('id_penguji') and int(r['id_penguji']) in valid_dosen:
            return f"Dosen {r['nama_penguji']} sudah terjadwal menguji Sidang KP {r['nama_mhs']} di jam yang sama!"

    # 2. Cek bentrok di tabel sidang_ta (Sempro / Sidang Akhir)
    sql_ta = """
        SELECT st.id_sidang_ta, st.jenis_sidang, st.ruangan, u.nama AS nama_mhs
        FROM sidang_ta st
        JOIN users u ON st.id_mahasiswa = u.id
        WHERE st.status_verifikasi = 'verified'
          AND st.tanggal_sidang = %s
          AND st.waktu_sidang = %s
    """
    params_ta: list = [tanggal_sidang, waktu_sidang]
    if exclude_ta_id:
        sql_ta += " AND st.id_sidang_ta != %s"
        params_ta.append(exclude_ta_id)

    cursor.execute(sql_ta, tuple(params_ta))
    for st in cursor.fetchall():
        if clean_room and (st.get('ruangan') or '').strip().lower() == clean_room:
            return f"Bentrok ruangan '{ruangan}' dengan Sidang {st['jenis_sidang'].upper()} TA {st['nama_mhs']}!"
        if valid_dosen:
            placeholders = ", ".join(["%s"] * len(valid_dosen))
            cursor.execute(f"""
                SELECT u.nama FROM penilaian_sidang_ta pn
                JOIN users u ON pn.id_dosen = u.id
                WHERE pn.id_sidang_ta = %s AND pn.id_dosen IN ({placeholders})
                LIMIT 1
            """, (st['id_sidang_ta'], *valid_dosen))
            bentrok_dosen = cursor.fetchone()
            if bentrok_dosen:
                return f"Dosen {bentrok_dosen['nama']} bentrok jadwal dengan {st['jenis_sidang'].upper()} TA {st['nama_mhs']}!"

    return None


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


# --- DASHBOARD & FITUR ADMIN & KAPRODI ---

@app.get('/dashboard/admin', name='dashboard_admin')
async def dashboard_admin(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            pengaturan = get_pengaturan_sistem(cursor)

            cursor.execute("""
                SELECT ps.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       p.judul_kp, u_penguji.nama AS nama_penguji
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                LEFT JOIN pengajuan_pembimbing p ON ps.id_mahasiswa = p.id_mahasiswa
                LEFT JOIN users u_penguji ON ps.id_penguji = u_penguji.id
                ORDER BY FIELD(ps.status_verifikasi, 'pending', 'verified', 'rejected'),
                         ps.created_at DESC, ps.id_sidang DESC
            """)
            daftar_sidang = cursor.fetchall()

            cursor.execute("""
                SELECT st.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       p.judul_ta, p.id_dosen_p1, p.id_dosen_p2,
                       d1.nama AS nama_p1, d2.nama AS nama_p2
                FROM sidang_ta st
                JOIN users u ON st.id_mahasiswa = u.id
                JOIN pengajuan_ta p ON st.id_pengajuan_ta = p.id_pengajuan
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id
                ORDER BY FIELD(st.status_verifikasi, 'pending', 'verified', 'rejected'),
                         st.created_at DESC, st.id_sidang_ta DESC
            """)
            daftar_sidang_ta = cursor.fetchall()

            cursor.execute("SELECT id, nama FROM users WHERE role = 'dosen' ORDER BY nama ASC")
            daftar_dosen = cursor.fetchall()

            # Statistik Funnel 6 Tahap Real-time
            cursor.execute("""
                SELECT COUNT(DISTINCT p.id_mahasiswa) AS total
                FROM pengajuan_pembimbing p
                LEFT JOIN pendaftaran_sidang ps ON p.id_mahasiswa = ps.id_mahasiswa
                WHERE p.status_final = 'accepted'
                  AND (ps.id_sidang IS NULL OR ps.nilai_akhir IS NULL OR TRIM(ps.nilai_akhir) = '')
            """)
            stat_kp_aktif = int(cursor.fetchone()['total'])

            cursor.execute("""
                SELECT COUNT(DISTINCT id_mahasiswa) AS total
                FROM pendaftaran_sidang
                WHERE status_verifikasi = 'verified' AND nilai_akhir IS NOT NULL AND TRIM(nilai_akhir) != ''
            """)
            stat_lulus_kp = int(cursor.fetchone()['total'])

            cursor.execute("""
                SELECT COUNT(*) AS total FROM pengajuan_ta
                WHERE status_ta IN ('bimbingan_proposal', 'siap_sempro', 'terjadwal_sempro')
            """)
            stat_pra_sempro = int(cursor.fetchone()['total'])

            cursor.execute("""
                SELECT COUNT(*) AS total FROM pengajuan_ta
                WHERE status_ta IN ('bimbingan_akhir', 'siap_sidang', 'terjadwal_sidang', 'revisi_akhir')
            """)
            stat_pasca_sempro = int(cursor.fetchone()['total'])

            cursor.execute("SELECT COUNT(*) AS total FROM pengajuan_ta WHERE status_ta = 'lulus'")
            stat_lulus_ta = int(cursor.fetchone()['total'])

            # Early Warning: Mahasiswa aktif KP/TA yang tidak input logbook > 30 hari
            cursor.execute("""
                SELECT u.nama, u.username AS npm, 'KP' AS tahap,
                       COALESCE(d1.nama, d2.nama, d3.nama, '-') AS nama_dosen,
                       DATEDIFF(CURDATE(), COALESCE(MAX(l.tanggal_bimbingan), DATE(p.created_at))) AS hari_pasif
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id AND p.status_p1 = 'accepted'
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id AND p.status_p2 = 'accepted'
                LEFT JOIN users d3 ON p.id_dosen_p3 = d3.id AND p.status_p3 = 'accepted'
                LEFT JOIN logbook l ON p.id_mahasiswa = l.id_mahasiswa
                LEFT JOIN pendaftaran_sidang ps ON p.id_mahasiswa = ps.id_mahasiswa
                WHERE p.status_final = 'accepted'
                  AND (ps.nilai_akhir IS NULL OR TRIM(ps.nilai_akhir) = '')
                GROUP BY p.id_pengajuan, u.nama, u.username, d1.nama, d2.nama, d3.nama, p.created_at
                HAVING hari_pasif > 30

                UNION ALL

                SELECT u.nama, u.username AS npm, 'TA' AS tahap,
                       COALESCE(d1.nama, '-') AS nama_dosen,
                       DATEDIFF(CURDATE(), COALESCE(MAX(lt.tanggal_bimbingan), DATE(ta.created_at))) AS hari_pasif
                FROM pengajuan_ta ta
                JOIN users u ON ta.id_mahasiswa = u.id
                LEFT JOIN users d1 ON ta.id_dosen_p1 = d1.id
                LEFT JOIN logbook_ta lt ON ta.id_pengajuan = lt.id_pengajuan_ta
                WHERE ta.status_ta NOT IN ('pending_plotting', 'ditolak', 'lulus')
                GROUP BY ta.id_pengajuan, u.nama, u.username, d1.nama, ta.created_at
                HAVING hari_pasif > 30
                ORDER BY hari_pasif DESC
                LIMIT 10
            """)
            mahasiswa_macet = cursor.fetchall()

            # Audit trail terbaru
            audit_logs = []
            try:
                cursor.execute("""
                    SELECT aksi, aktor, DATE_FORMAT(created_at, '%%d/%%m/%%Y %%H:%%i') AS waktu
                    FROM audit_log
                    ORDER BY id_log DESC LIMIT 6
                """)
                audit_logs = cursor.fetchall()
            except Exception:
                audit_logs = []
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dashboard_admin.html',
        context={
            'pendaftaran': daftar_sidang,
            'pendaftaran_ta': daftar_sidang_ta,
            'dosen': daftar_dosen,
            'user': user_info,
            'periode_akademik': pengaturan.get('periode_akademik', '2026/2027 Ganjil'),
            'nama_kaprodi': pengaturan.get('nama_kaprodi', ''),
            'nip_kaprodi': pengaturan.get('nip_kaprodi', ''),
            'gate_kp': bool(pengaturan.get('gate_kp', 1)),
            'gate_sidang_kp': bool(pengaturan.get('gate_sidang_kp', 1)),
            'gate_ta': bool(pengaturan.get('gate_ta', 1)),
            'maintenance_mode': bool(pengaturan.get('maintenance_mode', 0)),
            'stat_kp_aktif': stat_kp_aktif,
            'stat_lulus_kp': stat_lulus_kp,
            'stat_pra_sempro': stat_pra_sempro,
            'stat_pasca_sempro': stat_pasca_sempro,
            'stat_lulus_ta': stat_lulus_ta,
            'mahasiswa_macet': mahasiswa_macet,
            'audit_logs': audit_logs,
            'storage_used': hitung_ukuran_uploads(),
        }
    )


@app.post('/admin/verifikasi_sidang', name='admin_verifikasi_sidang')
async def admin_verifikasi_sidang(
    request: Request,
    id_sidang: int = Form(...),
    aksi: str = Form(...),
    tanggal_sidang: str = Form(None),
    waktu_sidang: str = Form(None),
    ruangan: str = Form(None),
    id_penguji: int = Form(None),
    catatan_admin: str = Form(None)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT ps.*, u.nama AS nama_mhs
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                WHERE ps.id_sidang = %s
            """, (id_sidang,))
            row_sidang = cursor.fetchone()
            if not row_sidang:
                flash(request, "Data pendaftaran sidang KP tidak ditemukan.", "danger")
                return RedirectResponse(url='/dashboard/admin', status_code=303)

            if aksi == 'terima':
                tgl = tanggal_sidang or None
                wkt = waktu_sidang or None
                rng = ruangan.strip() if ruangan and ruangan.strip() else None
                penguji = int(id_penguji) if id_penguji else None

                bentrok = cek_bentrok_jadwal_sidang(
                    cursor, tgl, wkt, rng, [penguji] if penguji else [], exclude_kp_id=id_sidang
                )
                if bentrok:
                    flash(request, bentrok, "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                cursor.execute("""
                    UPDATE pendaftaran_sidang
                    SET status_verifikasi = 'verified', tanggal_sidang = %s, waktu_sidang = %s,
                        ruangan = %s, id_penguji = %s, catatan_admin = NULL
                    WHERE id_sidang = %s
                """, (tgl, wkt, rng, penguji, id_sidang))
                catat_audit_log(cursor, request, f"Menetapkan jadwal Sidang KP {row_sidang['nama_mhs']} ({tgl} {wkt} @ {rng})")
                conn.commit()
                flash(request, "Berkas disetujui dan jadwal sidang KP berhasil diplot!", "success")
            elif aksi == 'tolak':
                catatan = catatan_admin.strip() if catatan_admin and catatan_admin.strip() else None
                cursor.execute("""
                    UPDATE pendaftaran_sidang
                    SET status_verifikasi = 'rejected', catatan_admin = %s
                    WHERE id_sidang = %s
                """, (catatan, id_sidang))
                catat_audit_log(cursor, request, f"Menolak berkas Sidang KP {row_sidang['nama_mhs']}")
                conn.commit()
                flash(request, "Pendaftaran sidang KP ditolak.", "warning")
            else:
                flash(request, "Aksi verifikasi tidak valid.", "danger")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memverifikasi sidang: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@app.post('/admin/ta/verifikasi_sidang', name='admin_ta_verifikasi_sidang')
async def admin_ta_verifikasi_sidang(
    request: Request,
    id_sidang_ta: int = Form(...),
    aksi: str = Form(...),
    tanggal_sidang: str = Form(None),
    waktu_sidang: str = Form(None),
    ruangan: str = Form(None),
    id_penguji_1: int = Form(None),
    id_penguji_2: int = Form(None),
    catatan_admin: str = Form(None)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT st.*, p.id_dosen_p1, p.id_dosen_p2, u.nama AS nama_mhs
                FROM sidang_ta st
                JOIN pengajuan_ta p ON st.id_pengajuan_ta = p.id_pengajuan
                JOIN users u ON st.id_mahasiswa = u.id
                WHERE st.id_sidang_ta = %s
                FOR UPDATE
            """, (id_sidang_ta,))
            st = cursor.fetchone()
            if not st:
                flash(request, "Data sidang TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dashboard/admin', status_code=303)

            if aksi == 'terima':
                if not id_penguji_1:
                    flash(request, "Minimal Penguji 1 wajib dipilih sebelum menjadwalkan sidang TA.", "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                pembimbing_ids = {int(st['id_dosen_p1'])}
                if st['id_dosen_p2']:
                    pembimbing_ids.add(int(st['id_dosen_p2']))

                if int(id_penguji_1) in pembimbing_ids or (id_penguji_2 and int(id_penguji_2) in pembimbing_ids):
                    flash(request, "Dosen penguji sidang TA harus di luar dosen pembimbing mahasiswa!", "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                if id_penguji_2 and int(id_penguji_1) == int(id_penguji_2):
                    flash(request, "Penguji 1 dan Penguji 2 tidak boleh sama!", "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                semua_dosen_terlibat = list(pembimbing_ids) + [int(id_penguji_1)]
                if id_penguji_2:
                    semua_dosen_terlibat.append(int(id_penguji_2))

                bentrok = cek_bentrok_jadwal_sidang(
                    cursor, tanggal_sidang, waktu_sidang, ruangan, semua_dosen_terlibat, exclude_ta_id=id_sidang_ta
                )
                if bentrok:
                    flash(request, bentrok, "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                cursor.execute("""
                    UPDATE sidang_ta
                    SET status_verifikasi = 'verified', tanggal_sidang = %s, waktu_sidang = %s,
                        ruangan = %s, catatan_admin = NULL
                    WHERE id_sidang_ta = %s
                """, (tanggal_sidang or None, waktu_sidang or None, ruangan.strip() if ruangan else None, id_sidang_ta))

                next_status = 'terjadwal_sempro' if st['jenis_sidang'] == 'sempro' else 'terjadwal_sidang'
                cursor.execute("UPDATE pengajuan_ta SET status_ta = %s WHERE id_pengajuan = %s", (next_status, st['id_pengajuan_ta']))

                tim_penilai = [(int(st['id_dosen_p1']), 'pembimbing_1')]
                if st['id_dosen_p2']:
                    tim_penilai.append((int(st['id_dosen_p2']), 'pembimbing_2'))
                tim_penilai.append((int(id_penguji_1), 'penguji_1'))
                if id_penguji_2:
                    tim_penilai.append((int(id_penguji_2), 'penguji_2'))

                for dosen_id, peran in tim_penilai:
                    cursor.execute("""
                        INSERT IGNORE INTO penilaian_sidang_ta (id_sidang_ta, id_dosen, peran)
                        VALUES (%s, %s, %s)
                    """, (id_sidang_ta, dosen_id, peran))

                catat_audit_log(cursor, request, f"Menetapkan jadwal {st['jenis_sidang'].upper()} TA {st['nama_mhs']}")
                conn.commit()
                flash(request, f"Jadwal {st['jenis_sidang'].upper()} TA & tim penguji berhasil ditetapkan!", "success")

            elif aksi == 'tolak':
                catatan = catatan_admin.strip() if catatan_admin and catatan_admin.strip() else None
                cursor.execute("""
                    UPDATE sidang_ta
                    SET status_verifikasi = 'rejected', catatan_admin = %s
                    WHERE id_sidang_ta = %s
                """, (catatan, id_sidang_ta))
                catat_audit_log(cursor, request, f"Menolak berkas {st['jenis_sidang'].upper()} TA {st['nama_mhs']}")
                conn.commit()
                flash(request, "Pendaftaran sidang TA ditolak.", "warning")
            else:
                flash(request, "Aksi verifikasi tidak valid.", "danger")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memverifikasi sidang TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@app.post('/admin/pengaturan/gate', name='admin_pengaturan_gate')
async def admin_pengaturan_gate(
    request: Request,
    gate_kp: str | None = Form(None),
    gate_sidang_kp: str | None = Form(None),
    gate_ta: str | None = Form(None)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE pengaturan_sistem
                SET gate_kp = %s, gate_sidang_kp = %s, gate_ta = %s
                WHERE id = 1
            """, (1 if gate_kp else 0, 1 if gate_sidang_kp else 0, 1 if gate_ta else 0))
            catat_audit_log(cursor, request, "Memperbarui saklar akses pendaftaran portal mahasiswa")
            conn.commit()
        flash(request, "Status akses portal mahasiswa berhasil diperbarui!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan pengaturan portal: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@app.post('/admin/pengaturan/sistem', name='admin_pengaturan_sistem')
async def admin_pengaturan_sistem(
    request: Request,
    periode_akademik: str = Form(...),
    nama_kaprodi: str = Form(""),
    nip_kaprodi: str = Form(""),
    maintenance_mode: str | None = Form(None)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE pengaturan_sistem
                SET periode_akademik = %s, nama_kaprodi = %s, nip_kaprodi = %s, maintenance_mode = %s
                WHERE id = 1
            """, (periode_akademik.strip(), nama_kaprodi.strip(), nip_kaprodi.strip(), 1 if maintenance_mode else 0))
            catat_audit_log(cursor, request, f"Mengubah konfigurasi akademik ({periode_akademik.strip()})")
            conn.commit()
        flash(request, "Konfigurasi periode & sistem kampus berhasil disimpan!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan konfigurasi sistem: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@app.post('/admin/pengumuman', name='admin_pengumuman')
async def admin_pengumuman(
    request: Request,
    target_role: str = Form('all'),
    judul_pengumuman: str = Form(...),
    isi_pengumuman: str = Form(...)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    if target_role not in ('all', 'mahasiswa', 'dosen'):
        target_role = 'all'

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO pengumuman (target_role, judul_pengumuman, isi_pengumuman, is_active, created_by)
                VALUES (%s, %s, %s, 1, %s)
            """, (target_role, judul_pengumuman.strip(), isi_pengumuman.strip(), int(request.session['user_id'])))
            catat_audit_log(cursor, request, f"Menayangkan pengumuman: {judul_pengumuman.strip()}")
            conn.commit()
        flash(request, "Pengumuman berhasil ditayangkan ke dashboard pengguna!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menayangkan pengumuman: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@app.post('/admin/import/users', name='admin_import_users')
async def admin_import_users(request: Request, file_import: UploadFile = File(...)):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    if not file_import or not file_import.filename or not file_import.filename.lower().endswith('.csv'):
        flash(request, "Silakan unggah file format .CSV (kolom: username, nama, role, password_default).", "danger")
        return RedirectResponse(url='/dashboard/admin', status_code=303)

    raw = await file_import.read()
    text_stream = io.StringIO(raw.decode('utf-8-sig', errors='ignore'))
    reader = csv.DictReader(text_stream)

    inserted = 0
    skipped = 0
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            for row in reader:
                uname = (row.get('username') or '').strip()
                nama = (row.get('nama') or '').strip()
                role = (row.get('role') or 'mahasiswa').strip().lower()
                pwd = (row.get('password_default') or uname or '123456').strip()

                if not uname or not nama or role not in ('mahasiswa', 'dosen', 'admin', 'kaprodi'):
                    skipped += 1
                    continue

                cursor.execute("SELECT id FROM users WHERE username = %s", (uname,))
                if cursor.fetchone():
                    skipped += 1
                    continue

                cursor.execute(
                    "INSERT INTO users (username, password, nama, role) VALUES (%s, %s, %s, %s)",
                    (uname, generate_password_hash(pwd), nama, role)
                )
                new_id = cursor.lastrowid
                if role == 'dosen':
                    cursor.execute(
                        "INSERT IGNORE INTO dosen (id_dosen, max_kuota, kuota_terpakai, max_kuota_ta, kuota_terpakai_ta) VALUES (%s, 2, 0, 4, 0)",
                        (new_id,)
                    )
                inserted += 1

            catat_audit_log(cursor, request, f"Import CSV akun massal ({inserted} berhasil, {skipped} dilewati)")
            conn.commit()
        flash(request, f"Import selesai: {inserted} akun ditambahkan, {skipped} baris dilewati/duplikat.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memproses file CSV: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@app.get('/admin/export/rekap_kp', name='admin_export_rekap_kp')
async def admin_export_rekap_kp(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT u.username AS npm, u.nama AS nama_mahasiswa, p.judul_kp,
                       COALESCE(d1.nama, d2.nama, d3.nama, '-') AS pembimbing,
                       ps.status_verifikasi, ps.tanggal_sidang, ps.ruangan,
                       COALESCE(dp.nama, '-') AS penguji, COALESCE(ps.nilai_akhir, '-') AS nilai_akhir
                FROM users u
                LEFT JOIN pengajuan_pembimbing p ON u.id = p.id_mahasiswa
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id AND p.status_p1 = 'accepted'
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id AND p.status_p2 = 'accepted'
                LEFT JOIN users d3 ON p.id_dosen_p3 = d3.id AND p.status_p3 = 'accepted'
                LEFT JOIN pendaftaran_sidang ps ON u.id = ps.id_mahasiswa
                LEFT JOIN users dp ON ps.id_penguji = dp.id
                WHERE u.role = 'mahasiswa'
                ORDER BY u.username ASC
            """)
            rows = cursor.fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['NPM', 'Nama Mahasiswa', 'Judul KP', 'Pembimbing', 'Status Sidang', 'Tanggal Sidang', 'Ruangan', 'Penguji', 'Nilai Akhir'])
    for r in rows:
        writer.writerow([
            r['npm'], r['nama_mahasiswa'], r['judul_kp'] or '-', r['pembimbing'],
            r['status_verifikasi'] or 'Belum Daftar', r['tanggal_sidang'] or '-',
            r['ruangan'] or '-', r['penguji'], r['nilai_akhir']
        ])

    csv_bytes = ("\ufeff" + output.getvalue()).encode('utf-8')
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=rekap_kerja_praktik_sikap.csv"}
    )


@app.get('/admin/export/rekap_ta', name='admin_export_rekap_ta')
async def admin_export_rekap_ta(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT u.username AS npm, u.nama AS nama_mahasiswa, ta.judul_ta,
                       COALESCE(d1.nama, '-') AS pembimbing_1, COALESCE(d2.nama, '-') AS pembimbing_2,
                       ta.status_ta, COALESCE(ta.nilai_akhir_angka, '-') AS nilai_angka,
                       COALESCE(ta.nilai_akhir_huruf, '-') AS nilai_huruf
                FROM pengajuan_ta ta
                JOIN users u ON ta.id_mahasiswa = u.id
                LEFT JOIN users d1 ON ta.id_dosen_p1 = d1.id
                LEFT JOIN users d2 ON ta.id_dosen_p2 = d2.id
                ORDER BY u.username ASC
            """)
            rows = cursor.fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['NPM', 'Nama Mahasiswa', 'Judul Tugas Akhir', 'Pembimbing 1', 'Pembimbing 2', 'Tahap TA', 'Nilai Angka', 'Nilai Huruf'])
    for r in rows:
        writer.writerow([
            r['npm'], r['nama_mahasiswa'], r['judul_ta'], r['pembimbing_1'],
            r['pembimbing_2'], r['status_ta'], r['nilai_angka'], r['nilai_huruf']
        ])

    csv_bytes = ("\ufeff" + output.getvalue()).encode('utf-8')
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=rekap_tugas_akhir_sikap.csv"}
    )


@app.get('/admin/backup/db', name='admin_backup_db')
async def admin_backup_db(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    lines = [
        f"-- SIKAP Database Backup ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})",
        "SET FOREIGN_KEY_CHECKS=0;\n"
    ]
    try:
        with conn.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            tables = [list(row.values())[0] for row in cursor.fetchall()]
            for tbl in tables:
                cursor.execute(f"SHOW CREATE TABLE `{tbl}`")
                create_stmt = cursor.fetchone()['Create Table']
                lines.append(f"DROP TABLE IF EXISTS `{tbl}`;")
                lines.append(f"{create_stmt};\n")

                cursor.execute(f"SELECT * FROM `{tbl}`")
                data_rows = cursor.fetchall()
                for drow in data_rows:
                    cols = ", ".join(f"`{k}`" for k in drow.keys())
                    vals = ", ".join("NULL" if v is None else conn.escape(str(v)) for v in drow.values())
                    lines.append(f"INSERT INTO `{tbl}` ({cols}) VALUES ({vals});")
                lines.append("")
            catat_audit_log(cursor, request, "Mengunduh backup database SQL penuh")
            conn.commit()
    finally:
        conn.close()

    lines.append("SET FOREIGN_KEY_CHECKS=1;\n")
    sql_dump = "\n".join(lines).encode('utf-8')
    fname = f"backup_db_sidang_kp_{datetime.now().strftime('%Y%m%d_%H%M')}.sql"
    return Response(
        content=sql_dump,
        media_type="application/sql",
        headers={"Content-Disposition": f"attachment; filename={fname}"}
    )


@app.get('/admin/storage/cleanup', name='admin_storage_cleanup')
async def admin_storage_cleanup(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    referenced_files: set[str] = set()
    try:
        with conn.cursor() as cursor:
            queries = [
                "SELECT foto_profil AS fn FROM users WHERE foto_profil IS NOT NULL",
                "SELECT file_proposal AS fn FROM pengajuan_pembimbing WHERE file_proposal IS NOT NULL",
                "SELECT file_progress AS fn FROM logbook WHERE file_progress IS NOT NULL",
                "SELECT file_laporan_final AS fn FROM pendaftaran_sidang WHERE file_laporan_final IS NOT NULL",
                "SELECT file_transkrip AS fn FROM pendaftaran_sidang WHERE file_transkrip IS NOT NULL",
                "SELECT file_krs AS fn FROM pendaftaran_sidang WHERE file_krs IS NOT NULL",
                "SELECT file_proposal_ta AS fn FROM pengajuan_ta WHERE file_proposal_ta IS NOT NULL",
                "SELECT file_progress AS fn FROM logbook_ta WHERE file_progress IS NOT NULL",
                "SELECT file_naskah AS fn FROM sidang_ta WHERE file_naskah IS NOT NULL",
                "SELECT file_turnitin AS fn FROM sidang_ta WHERE file_turnitin IS NOT NULL",
                "SELECT file_bebas_pustaka AS fn FROM sidang_ta WHERE file_bebas_pustaka IS NOT NULL",
                "SELECT file_revisi_final AS fn FROM sidang_ta WHERE file_revisi_final IS NOT NULL",
            ]
            for q in queries:
                cursor.execute(q)
                for r in cursor.fetchall():
                    if r['fn']:
                        referenced_files.add(os.path.basename(r['fn']))

            deleted_count = 0
            for folder in (UPLOAD_FOLDER, UPLOAD_LOGBOOK, UPLOAD_SIDANG, UPLOAD_PROFIL):
                if os.path.isdir(folder):
                    for fname in os.listdir(folder):
                        fpath = os.path.join(folder, fname)
                        if os.path.isfile(fpath) and fname not in referenced_files:
                            safe_remove_file(fpath)
                            deleted_count += 1

            catat_audit_log(cursor, request, f"Pembersihan storage uploads ({deleted_count} file yatim dihapus)")
            conn.commit()
        flash(request, f"Pembersihan selesai: {deleted_count} file lampiran tak terpakai berhasil dihapus.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal membersihkan storage: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)

# --- ROUTE OPERASIONAL ADMIN TAMBAHAN (KUOTA, INSTANSI, TA, MAHASISWA, AKUN) ---

@app.get('/admin/kuota_dosen', name='admin_kuota_dosen')
async def admin_kuota_dosen_get(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT u.id, u.username AS nidn, u.nama,
                       COALESCE(d.max_kuota, 2) AS max_kuota,
                       COALESCE(d.kuota_terpakai, 0) AS kuota_terpakai,
                       COALESCE(d.max_kuota_ta, 4) AS max_kuota_ta,
                       COALESCE(d.kuota_terpakai_ta, 0) AS kuota_terpakai_ta
                FROM users u
                LEFT JOIN dosen d ON u.id = d.id_dosen
                WHERE u.role = 'dosen'
                ORDER BY u.nama ASC
            """)
            daftar_dosen = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_kuota_dosen.html',
        context={'user': user_info, 'dosen': daftar_dosen}
    )


@app.post('/admin/kuota_dosen', name='admin_kuota_dosen_post')
async def admin_kuota_dosen_post(
    request: Request,
    id_dosen: int = Form(...),
    max_kuota: int = Form(...),
    max_kuota_ta: int = Form(...)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO dosen (id_dosen, max_kuota, kuota_terpakai, max_kuota_ta, kuota_terpakai_ta)
                VALUES (%s, %s, 0, %s, 0)
                ON DUPLICATE KEY UPDATE
                    max_kuota = VALUES(max_kuota),
                    max_kuota_ta = VALUES(max_kuota_ta)
            """, (id_dosen, max(0, max_kuota), max(0, max_kuota_ta)))
            catat_audit_log(cursor, request, f"Mengubah kuota bimbingan dosen ID {id_dosen} (KP={max_kuota}, TA={max_kuota_ta})")
            conn.commit()
        flash(request, "Kuota bimbingan dosen berhasil diperbarui!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui kuota dosen: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/kuota_dosen', status_code=303)


@app.get('/admin/instansi', name='admin_instansi')
async def admin_instansi_get(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT p.id_pengajuan, p.topik_kp, p.judul_kp, p.status_final,
                       u.nama AS nama_mahasiswa, u.username AS npm,
                       COALESCE(d1.nama, d2.nama, d3.nama, '-') AS pembimbing
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                LEFT JOIN users d1 ON p.id_dosen_p1 = d1.id AND p.status_p1 = 'accepted'
                LEFT JOIN users d2 ON p.id_dosen_p2 = d2.id AND p.status_p2 = 'accepted'
                LEFT JOIN users d3 ON p.id_dosen_p3 = d3.id AND p.status_p3 = 'accepted'
                ORDER BY p.id_pengajuan DESC
            """)
            daftar_kp = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_instansi.html',
        context={'user': user_info, 'daftar_kp': daftar_kp}
    )


# --- ROUTE OPERASIONAL TUGAS AKHIR (SEMPRO & SIDANG AKHIR) ---

def _ensure_ta_schedule_columns(cursor):
    """Memastikan kolom jadwal sempro, sidang TA, dan nilai tersedia di tabel pengajuan_ta."""
    alter_queries = [
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS jadwal_sempro DATETIME NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS ruang_sempro VARCHAR(100) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS penguji_1 VARCHAR(150) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS penguji_2 VARCHAR(150) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS jadwal_sidang_ta DATETIME NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS ruang_sidang_ta VARCHAR(100) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS nilai_akhir_angka DECIMAL(5,2) NULL",
        "ALTER TABLE pengajuan_ta ADD COLUMN IF NOT EXISTS nilai_akhir_huruf VARCHAR(5) NULL"
    ]
    for q in alter_queries:
        try:
            cursor.execute(q)
        except Exception:
            pass


@app.get('/admin/ta/sempro', name='admin_ta_sempro')
async def admin_ta_sempro_get(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            _ensure_ta_schedule_columns(cursor)
            conn.commit()

            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT ta.*, ta.id_pengajuan AS id, u.nama AS nama_mahasiswa, u.username AS npm
                FROM pengajuan_ta ta
                JOIN users u ON ta.id_mahasiswa = u.id
                ORDER BY ta.id_pengajuan DESC
            """)
            daftar_sempro = cursor.fetchall()

            cursor.execute("SELECT id, nama, username AS nidn FROM users WHERE role = 'dosen' ORDER BY nama ASC")
            daftar_dosen = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_ta_sempro.html',
        context={
            'user': user_info,
            'daftar_sempro': daftar_sempro,
            'daftar_dosen': daftar_dosen
        }
    )


@app.post('/admin/ta/sempro/plot', name='admin_ta_sempro_plot')
async def admin_ta_sempro_plot(
    request: Request,
    ta_id: int = Form(...),
    jadwal_sempro: str = Form(...),
    ruang_sempro: str = Form(...),
    penguji_1: str = Form(""),
    penguji_2: str = Form(""),
    status_ta: str = Form("terjadwal_sempro")
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    allowed_status = {
        'pending_plotting', 'bimbingan_proposal', 'siap_sempro',
        'terjadwal_sempro', 'bimbingan_akhir', 'siap_sidang',
        'terjadwal_sidang', 'revisi_akhir', 'lulus', 'ditolak'
    }
    if status_ta not in allowed_status:
        status_ta = 'terjadwal_sempro'

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            _ensure_ta_schedule_columns(cursor)
            jadwal_sql = jadwal_sempro.replace('T', ' ')
            if len(jadwal_sql) == 16:
                jadwal_sql += ':00'

            cursor.execute("""
                UPDATE pengajuan_ta
                SET jadwal_sempro = %s,
                    ruang_sempro = %s,
                    penguji_1 = %s,
                    penguji_2 = %s,
                    status_ta = %s
                WHERE id_pengajuan = %s
            """, (jadwal_sql, ruang_sempro.strip(), penguji_1.strip(), penguji_2.strip(), status_ta, ta_id))

            catat_audit_log(cursor, request, f"Menjadwalkan Sempro TA ID {ta_id} di {ruang_sempro} ({jadwal_sql})")
            conn.commit()
        flash(request, "Jadwal & Penguji Seminar Proposal berhasil disimpan!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan jadwal Sempro: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/ta/sempro', status_code=303)


@app.get('/admin/ta/sidang', name='admin_ta_sidang')
async def admin_ta_sidang_get(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            _ensure_ta_schedule_columns(cursor)
            conn.commit()

            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT ta.*, ta.id_pengajuan AS id, u.nama AS nama_mahasiswa, u.username AS npm
                FROM pengajuan_ta ta
                JOIN users u ON ta.id_mahasiswa = u.id
                ORDER BY ta.id_pengajuan DESC
            """)
            daftar_sidang_ta = cursor.fetchall()

            cursor.execute("SELECT id, nama, username AS nidn FROM users WHERE role = 'dosen' ORDER BY nama ASC")
            daftar_dosen = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_ta_sidang.html',
        context={
            'user': user_info,
            'daftar_sidang_ta': daftar_sidang_ta,
            'daftar_dosen': daftar_dosen
        }
    )


@app.post('/admin/ta/sidang/simpan', name='admin_ta_sidang_simpan')
async def admin_ta_sidang_simpan(
    request: Request,
    ta_id: int = Form(...),
    jadwal_sidang_ta: str = Form(""),
    ruang_sidang_ta: str = Form(""),
    penguji_1: str = Form(""),
    penguji_2: str = Form(""),
    nilai_akhir_angka: str = Form(""),
    status_ta: str = Form("terjadwal_sidang")
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    allowed_status = {
        'pending_plotting', 'bimbingan_proposal', 'siap_sempro',
        'terjadwal_sempro', 'bimbingan_akhir', 'siap_sidang',
        'terjadwal_sidang', 'revisi_akhir', 'lulus', 'ditolak'
    }
    if status_ta not in allowed_status:
        status_ta = 'terjadwal_sidang'

    jadwal_sql = None
    if jadwal_sidang_ta.strip():
        jadwal_sql = jadwal_sidang_ta.strip().replace('T', ' ')
        if len(jadwal_sql) == 16:
            jadwal_sql += ':00'

    angka_val = None
    huruf_val = None
    if nilai_akhir_angka.strip():
        angka_val = float(nilai_akhir_angka.strip())
        if angka_val >= 85:
            huruf_val = 'A'
        elif angka_val >= 80:
            huruf_val = 'A-'
        elif angka_val >= 75:
            huruf_val = 'B+'
        elif angka_val >= 70:
            huruf_val = 'B'
        elif angka_val >= 65:
            huruf_val = 'B-'
        elif angka_val >= 60:
            huruf_val = 'C+'
        elif angka_val >= 55:
            huruf_val = 'C'
        elif angka_val >= 40:
            huruf_val = 'D'
        else:
            huruf_val = 'E'
        if status_ta == 'terjadwal_sidang':
            status_ta = 'lulus' if angka_val >= 55 else 'ditolak'

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            _ensure_ta_schedule_columns(cursor)
            cursor.execute("""
                UPDATE pengajuan_ta
                SET jadwal_sidang_ta = COALESCE(%s, jadwal_sidang_ta),
                    ruang_sidang_ta = %s,
                    penguji_1 = %s,
                    penguji_2 = %s,
                    nilai_akhir_angka = %s,
                    nilai_akhir_huruf = %s,
                    status_ta = %s
                WHERE id_pengajuan = %s
            """, (
                jadwal_sql,
                ruang_sidang_ta.strip(),
                penguji_1.strip(),
                penguji_2.strip(),
                angka_val,
                huruf_val,
                status_ta,
                ta_id
            ))
            catat_audit_log(cursor, request, f"Memperbarui Sidang Akhir & Nilai TA ID {ta_id} (Nilai={angka_val}/{huruf_val})")
            conn.commit()
        flash(request, "Jadwal Sidang Akhir & Nilai Tugas Akhir berhasil diperbarui!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan data Sidang TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/ta/sidang', status_code=303)


@app.get('/admin/mahasiswa', name='admin_mahasiswa')
async def admin_mahasiswa_get(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("""
                SELECT u.id, u.username AS npm, u.nama, u.email, u.no_hp,
                       p.judul_kp, p.status_final AS status_kp,
                       ps.nilai_akhir AS nilai_kp,
                       ta.judul_ta, ta.status_ta, ta.nilai_akhir_huruf AS nilai_ta
                FROM users u
                LEFT JOIN pengajuan_pembimbing p ON u.id = p.id_mahasiswa
                LEFT JOIN pendaftaran_sidang ps ON u.id = ps.id_mahasiswa
                LEFT JOIN pengajuan_ta ta ON u.id = ta.id_mahasiswa
                WHERE u.role = 'mahasiswa'
                ORDER BY u.username ASC
            """)
            daftar_mahasiswa = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_mahasiswa.html',
        context={'user': user_info, 'mahasiswa': daftar_mahasiswa}
    )


@app.get('/admin/akun', name='admin_akun')
async def admin_akun_get(request: Request):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    user_id = int(request.session['user_id'])
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user_info = cursor.fetchone()

            cursor.execute("SELECT id, username, nama, role, email FROM users ORDER BY FIELD(role, 'admin', 'dosen', 'mahasiswa'), username ASC")
            daftar_akun = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_akun.html',
        context={'user': user_info, 'akun_list': daftar_akun}
    )


@app.post('/admin/akun/tambah', name='admin_akun_tambah')
async def admin_akun_tambah(
    request: Request,
    username: str = Form(...),
    nama: str = Form(...),
    role: str = Form(...),
    password: str = Form(...)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    uname = username.strip()
    if role not in ('mahasiswa', 'dosen', 'admin'):
        flash(request, "Role tidak valid.", "danger")
        return RedirectResponse(url='/admin/akun', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE username = %s", (uname,))
            if cursor.fetchone():
                flash(request, f"Username/NPM/NIDN '{uname}' sudah terdaftar!", "danger")
                return RedirectResponse(url='/admin/akun', status_code=303)

            cursor.execute(
                "INSERT INTO users (username, password, nama, role) VALUES (%s, %s, %s, %s)",
                (uname, generate_password_hash(password), nama.strip(), role)
            )
            new_id = cursor.lastrowid
            if role == 'dosen':
                cursor.execute(
                    "INSERT IGNORE INTO dosen (id_dosen, max_kuota, kuota_terpakai, max_kuota_ta, kuota_terpakai_ta) VALUES (%s, 2, 0, 4, 0)",
                    (new_id,)
                )
            catat_audit_log(cursor, request, f"Menambahkan akun baru: {uname} ({role})")
            conn.commit()
        flash(request, f"Akun {nama.strip()} ({role}) berhasil dibuat!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal membuat akun: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/akun', status_code=303)


@app.post('/admin/akun/reset_password', name='admin_akun_reset_password')
async def admin_akun_reset_password(
    request: Request,
    target_user_id: int = Form(...),
    password_baru: str = Form(...)
):
    redir = require_role(request, ('admin',))
    if redir:
        return redir

    if len(password_baru.strip()) < 4:
        flash(request, "Password baru minimal 4 karakter.", "danger")
        return RedirectResponse(url='/admin/akun', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT username, nama FROM users WHERE id = %s", (target_user_id,))
            target = cursor.fetchone()
            if not target:
                flash(request, "Akun pengguna tidak ditemukan.", "danger")
                return RedirectResponse(url='/admin/akun', status_code=303)

            cursor.execute(
                "UPDATE users SET password = %s WHERE id = %s",
                (generate_password_hash(password_baru.strip()), target_user_id)
            )
            catat_audit_log(cursor, request, f"Mereset password akun {target['username']} ({target['nama']})")
            conn.commit()
        flash(request, f"Password untuk {target['nama']} ({target['username']}) berhasil direset!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal mereset password: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/akun', status_code=303)

# --- ROUTE PROFIL PENGGUNA (MULTI-ROLE) ---

@app.get('/profil', name='profil_get')
async def profil_get(request: Request):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)

    user_id = int(request.session['user_id'])
    role = request.session.get('role', 'mahasiswa')

    conn = get_db_connection()
    user = None
    pengajuan_kp = None
    pengajuan_ta = None
    dosen_info = None

    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            user = cursor.fetchone()

            if role == 'mahasiswa':
                cursor.execute("""
                    SELECT p.*, u1.nama AS nama_dosen_p1, u2.nama AS nama_dosen_p2, u3.nama AS nama_dosen_p3
                    FROM pengajuan_pembimbing p
                    LEFT JOIN users u1 ON p.id_dosen_p1 = u1.id
                    LEFT JOIN users u2 ON p.id_dosen_p2 = u2.id
                    LEFT JOIN users u3 ON p.id_dosen_p3 = u3.id
                    WHERE p.id_mahasiswa = %s
                    ORDER BY p.id_pengajuan DESC LIMIT 1
                """, (user_id,))
                pengajuan_kp = cursor.fetchone()

                cursor.execute("""
                    SELECT t.*, u1.nama AS nama_dosen_p1, u2.nama AS nama_dosen_p2, u3.nama AS nama_dosen_p3
                    FROM pengajuan_ta t
                    LEFT JOIN users u1 ON t.id_dosen_p1 = u1.id
                    LEFT JOIN users u2 ON t.id_dosen_p2 = u2.id
                    LEFT JOIN users u3 ON t.id_dosen_p3 = u3.id
                    WHERE t.id_mahasiswa = %s
                    ORDER BY t.id_pengajuan DESC LIMIT 1
                """, (user_id,))
                pengajuan_ta = cursor.fetchone()

            elif role == 'dosen':
                cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (user_id,))
                dosen_info = cursor.fetchone()

    except Exception as e:
        flash(request, f"Gagal memuat data profil: {e}", "danger")
    finally:
        conn.close()

    if not user:
        user = {
            'id': user_id,
            'username': request.session.get('username', 'user'),
            'nama': request.session.get('nama', 'Pengguna'),
            'role': role,
            'email': '',
            'no_hp': '',
            'alamat': '',
            'foto_profil': None
        }

    return templates.TemplateResponse(
        request=request,
        name='profil.html',
        context={
            'user': user,
            'pengajuan_kp': pengajuan_kp,
            'pengajuan_ta': pengajuan_ta,
            'dosen_info': dosen_info
        }
    )


@app.post('/profil/upload-foto')
async def profil_upload_foto(
    request: Request,
    foto_profil: UploadFile = File(...)
):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)

    user_id = int(request.session['user_id'])
    filename_foto, file_path, err = await save_validated_upload(
        upload=foto_profil,
        target_dir=UPLOAD_PROFIL,
        prefix=f"user_{user_id}_profile",
        allowed_exts=ALLOWED_IMAGE_EXTENSIONS,
        max_bytes=MAX_PROFIL_BYTES,
        label="foto profil",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/profil', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("UPDATE users SET foto_profil = %s WHERE id = %s", (filename_foto, user_id))
            conn.commit()
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal memperbarui foto profil: {e}", "danger")
        return RedirectResponse(url='/profil', status_code=303)
    finally:
        conn.close()

    flash(request, "Foto profil berhasil diperbarui!", "success")
    return RedirectResponse(url='/profil', status_code=303)


@app.post('/profil/update-biodata')
async def profil_update_biodata(
    request: Request,
    nama: str = Form(...),
    email: str = Form(None),
    no_hp: str = Form(None),
    alamat: str = Form(None)
):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)

    user_id = int(request.session['user_id'])
    clean_nama = nama.strip()
    if not clean_nama:
        flash(request, "Nama tidak boleh kosong.", "danger")
        return RedirectResponse(url='/profil', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE users SET nama = %s, email = %s, no_hp = %s, alamat = %s WHERE id = %s
            """, (clean_nama, email.strip() if email else None, no_hp.strip() if no_hp else None, alamat.strip() if alamat else None, user_id))
            conn.commit()

        request.session['nama'] = clean_nama
        flash(request, "Biodata berhasil diperbarui!", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui biodata: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/profil', status_code=303)


@app.post('/profil/update-password')
async def profil_update_password(
    request: Request,
    password_lama: str = Form(...),
    password_baru: str = Form(...),
    confirm_password: str = Form(...)
):
    if 'user_id' not in request.session:
        return RedirectResponse(url='/login', status_code=303)

    user_id = int(request.session['user_id'])

    if password_baru != confirm_password:
        flash(request, "Konfirmasi password baru tidak cocok!", "danger")
        return RedirectResponse(url='/profil', status_code=303)

    if len(password_baru) < 4:
        flash(request, "Password baru minimal 4 karakter.", "danger")
        return RedirectResponse(url='/profil', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT password FROM users WHERE id = %s", (user_id,))
            user_db = cursor.fetchone()

            if user_db and check_password_hash(user_db['password'], password_lama):
                hashed_new = generate_password_hash(password_baru)
                cursor.execute("UPDATE users SET password = %s WHERE id = %s", (hashed_new, user_id))
                conn.commit()
                flash(request, "Password berhasil diubah!", "success")
            else:
                flash(request, "Password lama yang Anda masukkan salah!", "danger")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal mengubah password: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/profil', status_code=303)


# --- JALANKAN SERVER ---
if __name__ == '__main__':
    import socket
    import uvicorn

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
    except Exception:
        local_ip = "127.0.0.1"
    finally:
        s.close()

    print(f"\n  > Link Laptop : http://127.0.0.1:8000")
    print(f"  > Link HP     : http://{local_ip}:8000\n")

    module_name = os.path.splitext(os.path.basename(__file__))[0]
    uvicorn.run(f"{module_name}:app", host="0.0.0.0", port=8000, reload=True)