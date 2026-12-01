from fastapi import APIRouter, Request, Form, File, UploadFile
from fastapi.responses import RedirectResponse

from core.config import (
    UPLOAD_FOLDER, UPLOAD_LOGBOOK, UPLOAD_SIDANG,
    ALLOWED_PDF_EXTENSIONS, MAX_PROPOSAL_BYTES, MAX_PROGRESS_BYTES, MAX_SIDANG_BYTES,
    MIN_BIMBINGAN_SEMPRO, MIN_BIMBINGAN_SIDANG
)
from core.database import get_db_connection, get_pengaturan_sistem, ensure_ta_schedule_columns
from core.templates import templates, flash
from utils.security import require_role
from utils.files import save_validated_upload, safe_remove_file
from utils.akademik import (
    cek_sudah_lulus_kp, get_ta_logbook_stats, sinkronisasi_status_ta, get_sidebar_mahasiswa_context
)

router = APIRouter(prefix="/mahasiswa/ta", tags=["Mahasiswa TA"])


@router.get("/pengajuan", name="mahasiswa_ta_pengajuan")
async def mahasiswa_ta_pengajuan_get(request: Request):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            ensure_ta_schedule_columns(cursor)
            pengaturan = get_pengaturan_sistem(cursor)
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)
            lulus_kp = cek_sudah_lulus_kp(cursor, user_id)

            cursor.execute("""
                SELECT pt.*, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_ta pt
                LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON pt.id_dosen_p3 = u3.id
                WHERE pt.id_mahasiswa = %s
                ORDER BY pt.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()

            ta_stats = None
            sidang_ta_list = []
            if ta:
                sinkronisasi_status_ta(cursor, ta['id_pengajuan'])
                cursor.execute("""
                    SELECT pt.*, u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                    FROM pengajuan_ta pt
                    LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                    LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                    LEFT JOIN users u3 ON pt.id_dosen_p3 = u3.id
                    WHERE pt.id_pengajuan = %s
                """, (ta['id_pengajuan'],))
                ta = cursor.fetchone()
                ta_stats = get_ta_logbook_stats(cursor, ta['id_pengajuan'], ta['id_dosen_p1'], ta['id_dosen_p2'])

                cursor.execute("""
                    SELECT * FROM sidang_ta
                    WHERE id_pengajuan_ta = %s
                    ORDER BY id_sidang_ta DESC
                """, (ta['id_pengajuan'],))
                sidang_ta_list = cursor.fetchall()

            cursor.execute("""
                SELECT u.id, u.id AS id_dosen, u.nama, d.max_kuota_ta, d.kuota_terpakai_ta
                FROM users u
                JOIN dosen d ON u.id = d.id_dosen
                WHERE u.role = 'dosen'
                ORDER BY u.nama ASC
            """)
            daftar_dosen = cursor.fetchall()
            conn.commit()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_ta_pengajuan.html',
        context={
            'pengaturan': pengaturan,
            'lulus_kp': lulus_kp,
            'ta': ta,
            'ta_stats': ta_stats,
            'sidang_ta_list': sidang_ta_list,
            'daftar_dosen': daftar_dosen,
            'dosen_list': daftar_dosen,
            'min_sempro': MIN_BIMBINGAN_SEMPRO,
            'min_sidang': MIN_BIMBINGAN_SIDANG,
            **sidebar_ctx
        }
    )


@router.post("/pengajuan")
async def mahasiswa_ta_pengajuan_post(
    request: Request,
    judul_ta: str = Form(...),
    topik_ta: str = Form(...),
    id_dosen_p1: int = Form(...),
    id_dosen_p2: str = Form(""),
    id_dosen_p3: int = Form(0),
    file_proposal_ta: UploadFile = File(...)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    p2_id = int(id_dosen_p2) if id_dosen_p2 and id_dosen_p2.isdigit() else None

    if p2_id and p2_id == id_dosen_p1:
        flash(request, "Pembimbing 2 tidak boleh sama dengan Pembimbing 1!", "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    filename, file_path, err = await save_validated_upload(
        upload=file_proposal_ta,
        target_dir=UPLOAD_FOLDER,
        prefix=f"proposal_ta_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="Proposal Tugas Akhir",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            if not pengaturan.get('gate_ta', 1):
                safe_remove_file(file_path)
                flash(request, "Portal pengajuan Tugas Akhir sedang ditutup oleh Prodi.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            if not cek_sudah_lulus_kp(cursor, user_id):
                safe_remove_file(file_path)
                flash(request, "Syarat pengajuan TA: kamu harus sudah menyelesaikan & lulus Sidang KP terlebih dahulu.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            cursor.execute("""
                SELECT id_pengajuan FROM pengajuan_ta
                WHERE id_mahasiswa = %s AND status_final IN ('pending', 'accepted')
                LIMIT 1
            """, (user_id,))
            if cursor.fetchone():
                safe_remove_file(file_path)
                flash(request, "Kamu sudah memiliki pengajuan Tugas Akhir yang sedang diproses atau disetujui.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            cursor.execute("""
                INSERT INTO pengajuan_ta
                (id_mahasiswa, id_dosen_p1, id_dosen_p2, id_dosen_p3, judul_ta, topik_ta, file_proposal_ta, pilihan_aktif, status_p1, status_p2, status_p3, status_final, status_ta)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'pending', %s, 'pending', 'pending', 'pending_plotting')
            """, (
                user_id,
                id_dosen_p1,
                p2_id,
                id_dosen_p3 or id_dosen_p1,
                judul_ta.strip(),
                topik_ta.strip(),
                filename,
                'pending' if p2_id else None
            ))
            conn.commit()
        flash(request, "Pengajuan judul & pembimbing Tugas Akhir berhasil dikirim!", "success")
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal mengajukan Tugas Akhir: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)


@router.get("/logbook", name="mahasiswa_ta_logbook")
async def mahasiswa_ta_logbook_get(request: Request):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sidebar_ctx = get_sidebar_mahasiswa_context(cursor, user_id)

            cursor.execute("""
                SELECT pt.*, u1.nama AS nama_p1, u2.nama AS nama_p2
                FROM pengajuan_ta pt
                LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                WHERE pt.id_mahasiswa = %s AND pt.status_final = 'accepted'
                ORDER BY pt.id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()

            ta_stats = None
            logbooks_ta = []
            if ta:
                sinkronisasi_status_ta(cursor, ta['id_pengajuan'])
                ta_stats = get_ta_logbook_stats(cursor, ta['id_pengajuan'], ta['id_dosen_p1'], ta['id_dosen_p2'])
                cursor.execute("""
                    SELECT lt.*, u.nama AS nama_dosen
                    FROM logbook_ta lt
                    LEFT JOIN users u ON lt.id_dosen_tujuan = u.id
                    WHERE lt.id_pengajuan_ta = %s
                    ORDER BY lt.tanggal_bimbingan DESC, lt.id_logbook DESC
                """, (ta['id_pengajuan'],))
                logbooks_ta = cursor.fetchall()
            conn.commit()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='mahasiswa_ta_logbook.html',
        context={
            'ta': ta,
            'ta_stats': ta_stats,
            'logbooks_ta': logbooks_ta,
            'min_sempro': MIN_BIMBINGAN_SEMPRO,
            'min_sidang': MIN_BIMBINGAN_SIDANG,
            **sidebar_ctx
        }
    )


@router.post("/logbook")
async def mahasiswa_ta_logbook_post(
    request: Request,
    id_dosen_tujuan: int = Form(...),
    tahap: str = Form(...),
    tanggal_bimbingan: str = Form(...),
    topik_pembahasan: str = Form(...),
    file_progress: UploadFile = File(None)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    clean_tahap = tahap if tahap in ('proposal', 'akhir') else 'proposal'

    filename, file_path, err = await save_validated_upload(
        upload=file_progress,
        target_dir=UPLOAD_LOGBOOK,
        prefix=f"logbook_ta_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROGRESS_BYTES,
        label="Lampiran Progress TA",
        required=False
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT * FROM pengajuan_ta
                WHERE id_mahasiswa = %s AND status_final = 'accepted'
                ORDER BY id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()
            if not ta:
                safe_remove_file(file_path)
                flash(request, "Pengajuan TA kamu belum disetujui penuh oleh pembimbing.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

            valid_dosen = [int(ta['id_dosen_p1'])]
            if ta.get('id_dosen_p2'):
                valid_dosen.append(int(ta['id_dosen_p2']))
            if id_dosen_tujuan not in valid_dosen:
                safe_remove_file(file_path)
                flash(request, "Dosen tujuan bimbingan tidak sesuai dengan pembimbing TA kamu.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)

            cursor.execute("""
                INSERT INTO logbook_ta
                (id_pengajuan_ta, id_mahasiswa, id_dosen_tujuan, tahap, tanggal_bimbingan, topik_pembahasan, file_progress, status_acc)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
            """, (
                ta['id_pengajuan'],
                user_id,
                id_dosen_tujuan,
                clean_tahap,
                tanggal_bimbingan,
                topik_pembahasan.strip(),
                filename
            ))
            conn.commit()
        flash(request, "Logbook bimbingan Tugas Akhir berhasil disimpan.", "success")
    except Exception as e:
        conn.rollback()
        safe_remove_file(file_path)
        flash(request, f"Gagal menyimpan logbook TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/ta/logbook', status_code=303)


@router.post("/sidang")
async def mahasiswa_ta_sidang_post(
    request: Request,
    jenis_sidang: str = Form(...),
    file_naskah: UploadFile = File(...),
    file_turnitin: UploadFile = File(None),
    file_bebas_pustaka: UploadFile = File(None)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    clean_jenis = jenis_sidang if jenis_sidang in ('sempro', 'akhir') else 'sempro'

    naskah_name, naskah_path, err1 = await save_validated_upload(
        upload=file_naskah,
        target_dir=UPLOAD_SIDANG,
        prefix=f"{clean_jenis}_ta_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_SIDANG_BYTES,
        label="Naskah TA",
        required=True
    )
    if err1:
        flash(request, err1, "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    turnitin_name, turnitin_path, err2 = await save_validated_upload(
        upload=file_turnitin,
        target_dir=UPLOAD_SIDANG,
        prefix=f"turnitin_{clean_jenis}_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="Bukti Turnitin",
        required=False
    )
    if err2:
        safe_remove_file(naskah_path)
        flash(request, err2, "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    pustaka_name, pustaka_path, err3 = await save_validated_upload(
        upload=file_bebas_pustaka,
        target_dir=UPLOAD_SIDANG,
        prefix=f"bebas_pustaka_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_PROPOSAL_BYTES,
        label="Surat Bebas Pustaka",
        required=False
    )
    if err3:
        safe_remove_file(naskah_path)
        safe_remove_file(turnitin_path)
        flash(request, err3, "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT * FROM pengajuan_ta
                WHERE id_mahasiswa = %s AND status_final = 'accepted'
                ORDER BY id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()
            if not ta:
                for p in (naskah_path, turnitin_path, pustaka_path):
                    safe_remove_file(p)
                flash(request, "Pengajuan TA belum aktif.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            cursor.execute("""
                SELECT id_sidang_ta FROM sidang_ta
                WHERE id_pengajuan_ta = %s AND jenis_sidang = %s AND status_verifikasi IN ('pending', 'verified')
                LIMIT 1
            """, (ta['id_pengajuan'], clean_jenis))
            if cursor.fetchone():
                for p in (naskah_path, turnitin_path, pustaka_path):
                    safe_remove_file(p)
                flash(request, f"Pendaftaran {clean_jenis.upper()} sudah diajukan / terjadwal.", "warning")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            cursor.execute("""
                INSERT INTO sidang_ta
                (id_pengajuan_ta, id_mahasiswa, jenis_sidang, file_naskah, file_turnitin, file_bebas_pustaka, status_verifikasi)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending')
            """, (ta['id_pengajuan'], user_id, clean_jenis, naskah_name, turnitin_name, pustaka_name))
            conn.commit()
        flash(request, f"Pendaftaran {clean_jenis.upper()} berhasil dikirim ke Admin Prodi.", "success")
    except Exception as e:
        conn.rollback()
        for p in (naskah_path, turnitin_path, pustaka_path):
            safe_remove_file(p)
        flash(request, f"Gagal mendaftar sidang TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)


@router.post("/revisi")
async def mahasiswa_ta_revisi_post(
    request: Request,
    file_revisi_final: UploadFile = File(...)
):
    guard = require_role(request, ('mahasiswa',))
    if guard:
        return guard

    user_id = request.session['user_id']
    rev_name, rev_path, err = await save_validated_upload(
        upload=file_revisi_final,
        target_dir=UPLOAD_SIDANG,
        prefix=f"revisi_ta_{user_id}",
        allowed_exts=ALLOWED_PDF_EXTENSIONS,
        max_bytes=MAX_SIDANG_BYTES,
        label="Berkas Revisi Akhir TA",
        required=True
    )
    if err:
        flash(request, err, "danger")
        return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id_pengajuan FROM pengajuan_ta
                WHERE id_mahasiswa = %s AND status_final = 'accepted'
                ORDER BY id_pengajuan DESC LIMIT 1
            """, (user_id,))
            ta = cursor.fetchone()
            if not ta:
                safe_remove_file(rev_path)
                flash(request, "Data TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)

            cursor.execute("""
                UPDATE sidang_ta
                SET file_revisi_final = %s
                WHERE id_pengajuan_ta = %s AND jenis_sidang = 'akhir'
                ORDER BY id_sidang_ta DESC LIMIT 1
            """, (rev_name, ta['id_pengajuan']))
            conn.commit()
        flash(request, "Berkas revisi Tugas Akhir berhasil diunggah.", "success")
    except Exception as e:
        conn.rollback()
        safe_remove_file(rev_path)
        flash(request, f"Gagal mengunggah berkas revisi: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/mahasiswa/ta/pengajuan', status_code=303)