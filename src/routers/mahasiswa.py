from datetime import datetime
from fastapi import APIRouter, Request, Form, File, UploadFile
from fastapi.responses import RedirectResponse

from core.config import (
    UPLOAD_FOLDER, UPLOAD_LOGBOOK, UPLOAD_SIDANG,
    ALLOWED_PDF_EXTENSIONS, MAX_PROPOSAL_BYTES, MAX_PROGRESS_BYTES, MAX_SIDANG_BYTES
)
from core.database import get_db_connection, get_pengaturan_sistem
from core.templates import templates, flash
from utils.security import require_role
from utils.files import save_validated_upload, safe_remove_file
from utils.akademik import get_sidebar_mahasiswa_context

router = APIRouter(tags=["Mahasiswa KP"])


def _get_pembimbing_aktif_expr(alias: str = "p") -> str:
    return f"""
        CASE
            WHEN {alias}.status_p1 = 'accepted' THEN {alias}.id_dosen_p1
            WHEN {alias}.status_p2 = 'accepted' THEN {alias}.id_dosen_p2
            WHEN {alias}.status_p3 = 'accepted' THEN {alias}.id_dosen_p3
            ELSE {alias}.id_dosen_p1
        END
    """


@router.get("/dashboard/mahasiswa", name="dashboard_mahasiswa")
async def dashboard_mahasiswa(request: Request):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT p.*, u.nama AS nama_dosen, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_pembimbing p
                LEFT JOIN users u ON u.id = ({pembimbing_expr})
                LEFT JOIN users u1 ON p.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON p.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON p.id_dosen_p3 = u3.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan = cursor.fetchone()

            cursor.execute("""
                SELECT * FROM logbook
                WHERE id_mahasiswa = %s
                ORDER BY tanggal_bimbingan DESC, id_logbook DESC
            """, (user_id,))
            logbooks = cursor.fetchall()

            cursor.execute("""
                SELECT ps.*, u.nama AS nama_penguji
                FROM pendaftaran_sidang ps
                LEFT JOIN users u ON ps.id_penguji = u.id
                WHERE ps.id_mahasiswa = %s
                ORDER BY ps.id_sidang DESC LIMIT 1
            """, (user_id,))
            sidang_detail = cursor.fetchone()

            cursor.execute("""
                SELECT pt.*, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_ta pt
                LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON pt.id_dosen_p3 = u3.id
                WHERE pt.id_mahasiswa = %s
                ORDER BY pt.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta_detail = cursor.fetchone()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dashboard_mahasiswa.html',
        context={
            'pengaturan': pengaturan,
            'pengajuan': pengajuan,
            'logbooks': logbooks,
            'sidang_detail': sidang_detail,
            'ta_detail': ta_detail,
            **sidebar_ctx
        }
    )


@router.get("/mahasiswa/pengajuan", name="mahasiswa_pengajuan")
async def mahasiswa_pengajuan_get(request: Request):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT p.*, u.nama AS nama_dosen, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_pembimbing p
                LEFT JOIN users u ON u.id = ({pembimbing_expr})
                LEFT JOIN users u1 ON p.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON p.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON p.id_dosen_p3 = u3.id
                WHERE p.id_mahasiswa = %s
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan = cursor.fetchone()

            cursor.execute("""
                SELECT u.id, u.id AS id_dosen, u.nama, d.max_kuota, d.kuota_terpakai
                FROM users u
                JOIN dosen d ON u.id = d.id_dosen
                WHERE u.role = 'dosen'
                ORDER BY u.nama ASC
            """)
            daftar_dosen = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_pengajuan.html',
        context={
            'pengaturan': pengaturan,
            'pengajuan': pengajuan,
            'daftar_dosen': daftar_dosen,
            'dosen_list': daftar_dosen,
            **sidebar_ctx
        }
    )

@router.post("/mahasiswa/pengajuan")
async def mahasiswa_pengajuan_post(
    request: Request,
    judul_kp: str = Form(...),
    topik_kp: str = Form(...),
    id_dosen_p1: int = Form(...),
    id_dosen_p2: int = Form(...),
    id_dosen_p3: int = Form(0),
    file_proposal: UploadFile = File(...)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    pilihan = [d for d in (id_dosen_p1, id_dosen_p2, id_dosen_p3) if d]
    if len(pilihan) != len(set(pilihan)):
        flash(request, "Pilihan dosen pembimbing 1, 2, dan 3 tidak boleh sama!", "danger")
        return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

    filename, file_path, err = await save_validated_upload(
        upload=file_proposal,
        target_dir=UPLOAD_FOLDER,
        prefix=f"proposal_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="Proposal KP",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            if not pengaturan.get('gate_kp', 1):
                safe_remove_file(file_path)
                flash(request, "Portal pengajuan pembimbing KP sedang ditutup oleh Prodi.", "warning")
                return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

            cursor.execute("""
                SELECT id_pengajuan FROM pengajuan_pembimbing
                WHERE id_mahasiswa = %s AND status_final IN ('waiting', 'accepted')
                LIMIT 1
            """, (user_id,))
            if cursor.fetchone():
                safe_remove_file(file_path)
                flash(request, "Kamu sudah memiliki pengajuan KP yang aktif atau sudah diterima!", "warning")
                return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)

            cursor.execute("""
                INSERT INTO pengajuan_pembimbing
                (id_mahasiswa, id_dosen_p1, id_dosen_p2, id_dosen_p3, judul_kp, topik_kp, file_proposal, pilihan_aktif, status_p1, status_p2, status_p3, status_final)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'pending', 'in_queue', 'in_queue', 'waiting')
            """, (
                user_id,
                id_dosen_p1,
                id_dosen_p2,
                id_dosen_p3,
                judul_kp.strip(),
                topik_kp.strip(),
                filename
            ))
            conn.commit()
        flash(request, "Pengajuan pembimbing KP berhasil dikirim!", "success")
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal mengirim pengajuan KP: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/pengajuan', status_code=303)


@router.get("/mahasiswa/logbook", name="mahasiswa_logbook")
async def mahasiswa_logbook_get(request: Request):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT p.*, u.nama AS nama_dosen
                FROM pengajuan_pembimbing p
                LEFT JOIN users u ON u.id = ({pembimbing_expr})
                WHERE p.id_mahasiswa = %s AND p.status_final = 'accepted'
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan = cursor.fetchone()

            cursor.execute("""
                SELECT * FROM logbook
                WHERE id_mahasiswa = %s
                ORDER BY tanggal_bimbingan DESC, id_logbook DESC
            """, (user_id,))
            logbooks = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_logbook.html',
        context={
            'pengajuan': pengajuan,
            'logbooks': logbooks,
            **sidebar_ctx
        }
    )


@router.post("/mahasiswa/logbook")
async def mahasiswa_logbook_post(
    request: Request,
    tanggal_bimbingan: str = Form(...),
    topik_pembahasan: str = Form(...),
    file_progress: UploadFile = File(None)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    filename, file_path, err = await save_validated_upload(
        upload=file_progress,
        target_dir=UPLOAD_LOGBOOK,
        prefix=f"logbook_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROGRESS_BYTES,
        label="Lampiran Progress",
        required=False
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/logbook', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id_pengajuan FROM pengajuan_pembimbing
                WHERE id_mahasiswa = %s AND status_final = 'accepted'
                ORDER BY id_pengajuan DESC LIMIT 1
            """, (user_id,))
            if not cursor.fetchone():
                safe_remove_file(file_path)
                flash(request, "Kamu belum memiliki dosen pembimbing KP yang disetujui.", "warning")
                return RedirectResponse(url='/mahasiswa/logbook', status_code=303)

            cursor.execute("""
                INSERT INTO logbook (id_mahasiswa, tanggal_bimbingan, topik_pembahasan, file_progress, status_acc)
                VALUES (%s, %s, %s, %s, 'pending')
            """, (user_id, tanggal_bimbingan, topik_pembahasan.strip(), filename))
            conn.commit()
        flash(request, "Logbook bimbingan KP berhasil ditambahkan.", "success")
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal menyimpan logbook: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/logbook', status_code=303)


@router.get("/mahasiswa/sidang", name="mahasiswa_sidang")
async def mahasiswa_sidang_get(request: Request):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT p.*, u.nama AS nama_dosen
                FROM pengajuan_pembimbing p
                LEFT JOIN users u ON u.id = ({pembimbing_expr})
                WHERE p.id_mahasiswa = %s AND p.status_final = 'accepted'
                ORDER BY p.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            pengajuan = cursor.fetchone()

            cursor.execute("""
                SELECT ps.*, u.nama AS nama_penguji
                FROM pendaftaran_sidang ps
                LEFT JOIN users u ON ps.id_penguji = u.id
                WHERE ps.id_mahasiswa = %s
                ORDER BY ps.id_sidang DESC LIMIT 1
            """, (user_id,))
            sidang_detail = cursor.fetchone()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_sidang.html',
        context={
            'pengaturan': pengaturan,
            'pengajuan': pengajuan,
            'sidang_detail': sidang_detail,
            **sidebar_ctx
        }
    )


@router.post("/mahasiswa/sidang")
async def mahasiswa_sidang_post(
    request: Request,
    file_laporan_final: UploadFile = File(...),
    file_transkrip: UploadFile = File(...),
    file_krs: UploadFile = File(...)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    lap_name, lap_path, err1 = await save_validated_upload(
        upload=file_laporan_final,
        target_dir=UPLOAD_SIDANG,
        prefix=f"laporan_kp_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_SIDANG_BYTES,
        label="Laporan Final KP",
        required=True
    )
    if err1:
        flash(request, err1, "danger")
        return RedirectResponse(url='/mahasiswa/sidang', status_code=303)

    tr_name, tr_path, err2 = await save_validated_upload(
        upload=file_transkrip,
        target_dir=UPLOAD_SIDANG,
        prefix=f"transkrip_kp_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="Transkrip Nilai",
        required=True
    )
    if err2:
        safe_remove_file(lap_path)
        flash(request, err2, "danger")
        return RedirectResponse(url='/mahasiswa/sidang', status_code=303)

    krs_name, krs_path, err3 = await save_validated_upload(
        upload=file_krs,
        target_dir=UPLOAD_SIDANG,
        prefix=f"krs_kp_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="KRS Aktif",
        required=True
    )
    if err3:
        safe_remove_file(lap_path)
        safe_remove_file(tr_path)
        flash(request, err3, "danger")
        return RedirectResponse(url='/mahasiswa/sidang', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            if not pengaturan.get('gate_sidang_kp', 1):
                for p in (lap_path, tr_path, krs_path):
                    safe_remove_file(p)
                flash(request, "Pendaftaran sidang KP sedang ditutup oleh Prodi.", "warning")
                return RedirectResponse(url='/mahasiswa/sidang', status_code=303)

            cursor.execute(
                "SELECT COUNT(*) AS total_acc FROM logbook WHERE id_mahasiswa = %s AND status_acc = 'approved'",
                (user_id,)
            )
            acc_total = int(cursor.fetchone()['total_acc'])
            if acc_total < 6:
                for p in (lap_path, tr_path, krs_path):
                    safe_remove_file(p)
                flash(request, f"Minimal 6 logbook ACC untuk mendaftar sidang KP (saat ini: {acc_total}/6).", "warning")
                return RedirectResponse(url='/mahasiswa/sidang', status_code=303)

            cursor.execute("""
                SELECT id_sidang FROM pendaftaran_sidang
                WHERE id_mahasiswa = %s AND status_verifikasi IN ('pending', 'verified')
                LIMIT 1
            """, (user_id,))
            if cursor.fetchone():
                for p in (lap_path, tr_path, krs_path):
                    safe_remove_file(p)
                flash(request, "Pendaftaran sidang KP kamu sudah masuk / terverifikasi.", "warning")
                return RedirectResponse(url='/mahasiswa/sidang', status_code=303)

            cursor.execute("""
                INSERT INTO pendaftaran_sidang (id_mahasiswa, file_laporan_final, file_transkrip, file_krs, status_verifikasi)
                VALUES (%s, %s, %s, %s, 'pending')
            """, (user_id, lap_name, tr_name, krs_name))
            conn.commit()
        flash(request, "Berkas pendaftaran sidang KP berhasil dikirim ke Admin.", "success")
    except Exception as e:
        conn.rollback()
        for p in (lap_path, tr_path, krs_path):
            safe_remove_file(p)
        flash(request, f"Gagal mendaftar sidang KP: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/sidang', status_code=303)