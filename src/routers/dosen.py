from fastapi import APIRouter, Request, Form
from fastapi.responses import RedirectResponse

from core.database import get_db_connection, kirim_notifikasi
from core.templates import templates, flash
from utils.security import require_role

router = APIRouter(tags=["Dosen KP"])


def _get_pembimbing_aktif_expr(alias: str = "p") -> str:
    return f"""
        CASE
            WHEN {alias}.status_p1 = 'accepted' THEN {alias}.id_dosen_p1
            WHEN {alias}.status_p2 = 'accepted' THEN {alias}.id_dosen_p2
            WHEN {alias}.status_p3 = 'accepted' THEN {alias}.id_dosen_p3
            ELSE {alias}.id_dosen_p1
        END
    """


def _get_dosen_sidebar_counts(cursor, dosen_id: int) -> dict:
    """Ambil jumlah pengajuan KP masuk & pengajuan TA pending untuk badge sidebar dosen."""
    cursor.execute("""
        SELECT COUNT(*) AS total FROM pengajuan_pembimbing
        WHERE status_final = 'waiting'
          AND (
              (pilihan_aktif = 1 AND id_dosen_p1 = %s AND status_p1 = 'pending')
              OR (pilihan_aktif = 2 AND id_dosen_p2 = %s AND status_p2 = 'pending')
              OR (pilihan_aktif = 3 AND id_dosen_p3 = %s AND status_p3 = 'pending')
          )
    """, (dosen_id, dosen_id, dosen_id))
    kp_row = cursor.fetchone()

    cursor.execute("""
        SELECT COUNT(*) AS total FROM pengajuan_ta
        WHERE (id_dosen_p1 = %s AND status_p1 = 'pending' AND status_final = 'pending')
           OR (id_dosen_p2 = %s AND status_p2 = 'pending' AND status_final = 'pending')
    """, (dosen_id, dosen_id))
    ta_row = cursor.fetchone()

    return {
        'pengajuan_ta_pending_count': int(ta_row['total']) if ta_row else 0,
        'kp_pending_count': int(kp_row['total']) if kp_row else 0,
    }


@router.get("/dashboard/dosen", name="dashboard_dosen")
async def dashboard_dosen(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (dosen_id,))
            dosen_info = cursor.fetchone()

            cursor.execute("""
                SELECT p.*, u.nama AS nama_mahasiswa, u.username AS npm
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                WHERE p.status_final = 'waiting'
                  AND (
                      (p.pilihan_aktif = 1 AND p.id_dosen_p1 = %s AND p.status_p1 = 'pending')
                      OR (p.pilihan_aktif = 2 AND p.id_dosen_p2 = %s AND p.status_p2 = 'pending')
                      OR (p.pilihan_aktif = 3 AND p.id_dosen_p3 = %s AND p.status_p3 = 'pending')
                  )
                ORDER BY p.id_pengajuan DESC
            """, (dosen_id, dosen_id, dosen_id))
            pengajuan = cursor.fetchall()

            cursor.execute(f"""
                SELECT p.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       (SELECT COUNT(*) FROM logbook l WHERE l.id_mahasiswa = p.id_mahasiswa AND l.status_acc = 'approved') AS logbook_acc,
                       (SELECT COUNT(*) FROM logbook l WHERE l.id_mahasiswa = p.id_mahasiswa AND l.status_acc = 'pending') AS logbook_pending
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                WHERE ({pembimbing_expr}) = %s
                  AND p.status_final = 'accepted'
                  AND NOT EXISTS (
                      SELECT 1 FROM pendaftaran_sidang ps
                      WHERE ps.id_mahasiswa = p.id_mahasiswa
                        AND ps.nilai_akhir IS NOT NULL
                        AND TRIM(ps.nilai_akhir) != ''
                  )
                ORDER BY u.nama ASC
            """, (dosen_id,))
            bimbingan_kp = cursor.fetchall()

            cursor.execute("""
                SELECT pt.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       CASE WHEN pt.id_dosen_p1 = %s THEN 'Pembimbing 1' ELSE 'Pembimbing 2' END AS peran_pembimbing
                FROM pengajuan_ta pt
                JOIN users u ON pt.id_mahasiswa = u.id
                WHERE (pt.id_dosen_p1 = %s OR pt.id_dosen_p2 = %s)
                  AND pt.status_final = 'accepted'
                  AND pt.status_ta != 'lulus'
                ORDER BY u.nama ASC
            """, (dosen_id, dosen_id, dosen_id))
            bimbingan_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dashboard_dosen.html',
        context={
            'dosen_info': dosen_info,
            'pengajuan': pengajuan,
            'bimbingan_kp': bimbingan_kp,
            'bimbingan_ta': bimbingan_ta,
            **counts
        }
    )


@router.get("/dosen/pengajuan/{id_pengajuan}/{aksi}")
async def dosen_aksi_pengajuan(request: Request, id_pengajuan: int, aksi: str):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    if aksi not in ('terima', 'tolak'):
        flash(request, "Aksi pengajuan tidak valid.", "danger")
        return RedirectResponse(url='/dashboard/dosen', status_code=303)

    dosen_id = request.session['user_id']
    nama_dosen = request.session.get('nama') or 'Dosen Pembimbing'
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM pengajuan_pembimbing WHERE id_pengajuan = %s", (id_pengajuan,))
            kp = cursor.fetchone()
            if not kp or kp['status_final'] != 'waiting':
                flash(request, "Data pengajuan KP tidak ditemukan atau sudah diproses.", "warning")
                return RedirectResponse(url='/dashboard/dosen', status_code=303)

            aktif = int(kp.get('pilihan_aktif') or 1)
            is_turn = (
                (aktif == 1 and kp['id_dosen_p1'] == dosen_id and kp['status_p1'] == 'pending') or
                (aktif == 2 and kp['id_dosen_p2'] == dosen_id and kp['status_p2'] == 'pending') or
                (aktif == 3 and kp['id_dosen_p3'] == dosen_id and kp['status_p3'] == 'pending')
            )
            if not is_turn:
                flash(request, "Pengajuan ini bukan giliran Anda saat ini.", "warning")
                return RedirectResponse(url='/dashboard/dosen', status_code=303)

            if aksi == 'terima':
                cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (dosen_id,))
                dosen_row = cursor.fetchone()
                max_k = int(dosen_row['max_kuota']) if dosen_row else 2
                used_k = int(dosen_row['kuota_terpakai']) if dosen_row else 0
                if used_k >= max_k:
                    flash(request, "Kuota bimbingan KP Anda sudah penuh!", "warning")
                    return RedirectResponse(url='/dashboard/dosen', status_code=303)

                col_status = f"status_p{aktif}"
                cursor.execute(f"""
                    UPDATE pengajuan_pembimbing
                    SET {col_status} = 'accepted', status_final = 'accepted'
                    WHERE id_pengajuan = %s
                """, (id_pengajuan,))
                cursor.execute(
                    "UPDATE dosen SET kuota_terpakai = kuota_terpakai + 1 WHERE id_dosen = %s",
                    (dosen_id,)
                )
                kirim_notifikasi(
                    cursor,
                    kp['id_mahasiswa'],
                    "Pengajuan Pembimbing KP Disetujui",
                    f"{nama_dosen} menyetujui pengajuan pembimbing KP Anda. Silakan mulai mengisi logbook.",
                    kategori="acc",
                    link="/mahasiswa/logbook"
                )
                conn.commit()
                flash(request, "Pengajuan pembimbing KP berhasil disetujui.", "success")
            else:
                col_status = f"status_p{aktif}"
                if aktif == 1 and kp.get('id_dosen_p2'):
                    cursor.execute("""
                        UPDATE pengajuan_pembimbing
                        SET status_p1 = 'rejected', pilihan_aktif = 2, status_p2 = 'pending'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    kirim_notifikasi(
                        cursor,
                        kp['id_mahasiswa'],
                        "Pengajuan KP Diteruskan ke Pilihan 2",
                        f"{nama_dosen} belum dapat membimbing; pengajuan diteruskan ke dosen pilihan 2.",
                        kategori="info",
                        link="/mahasiswa/pengajuan"
                    )
                    flash(request, "Pengajuan ditolak dan otomatis diteruskan ke Dosen Pilihan 2.", "info")
                elif aktif == 2 and kp.get('id_dosen_p3'):
                    cursor.execute("""
                        UPDATE pengajuan_pembimbing
                        SET status_p2 = 'rejected', pilihan_aktif = 3, status_p3 = 'pending'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    kirim_notifikasi(
                        cursor,
                        kp['id_mahasiswa'],
                        "Pengajuan KP Diteruskan ke Pilihan 3",
                        f"{nama_dosen} belum dapat membimbing; pengajuan diteruskan ke dosen pilihan 3.",
                        kategori="info",
                        link="/mahasiswa/pengajuan"
                    )
                    flash(request, "Pengajuan ditolak dan otomatis diteruskan ke Dosen Pilihan 3.", "info")
                else:
                    cursor.execute(f"""
                        UPDATE pengajuan_pembimbing
                        SET {col_status} = 'rejected', status_final = 'rejected'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    kirim_notifikasi(
                        cursor,
                        kp['id_mahasiswa'],
                        "Pengajuan Pembimbing KP Ditolak",
                        "Pilihan dosen pembimbing KP Anda belum disetujui. Silakan ajukan ulang.",
                        kategori="revisi",
                        link="/mahasiswa/pengajuan"
                    )
                    flash(request, "Pengajuan pembimbing KP telah ditolak.", "info")
                conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Terjadi kesalahan saat memproses pengajuan: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/dosen', status_code=303)


@router.get("/dosen/logbook", name="dosen_logbook")
async def dosen_logbook_get(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT l.*, u.nama AS nama_mahasiswa, u.username AS npm, p.judul_kp
                FROM logbook l
                JOIN users u ON l.id_mahasiswa = u.id
                JOIN pengajuan_pembimbing p ON p.id_mahasiswa = l.id_mahasiswa AND p.status_final = 'accepted'
                WHERE ({pembimbing_expr}) = %s
                ORDER BY (l.status_acc = 'pending') DESC, l.tanggal_bimbingan DESC, l.id_logbook DESC
            """, (dosen_id,))
            logbooks = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_logbook.html',
        context={
            'logbook': logbooks,
            'logbooks': logbooks,
            **counts
        }
    )


@router.post("/dosen/logbook/validasi")
async def dosen_logbook_validasi(
    request: Request,
    id_logbook: int = Form(...),
    status: str = Form("approved")
):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    clean_status = status if status in ('approved', 'rejected') else 'approved'
    nama_dosen = request.session.get('nama') or 'Dosen Pembimbing'

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id_mahasiswa, tanggal_bimbingan FROM logbook WHERE id_logbook = %s",
                (id_logbook,)
            )
            lb = cursor.fetchone()

            cursor.execute("""
                UPDATE logbook
                SET status_acc = %s
                WHERE id_logbook = %s
            """, (clean_status, id_logbook))

            if lb:
                tgl_str = str(lb.get('tanggal_bimbingan') or '')
                if clean_status == 'approved':
                    kirim_notifikasi(
                        cursor,
                        lb['id_mahasiswa'],
                        "Logbook KP Disetujui",
                        f"{nama_dosen} menyetujui logbook bimbingan KP tanggal {tgl_str}.",
                        kategori="acc",
                        link="/mahasiswa/logbook"
                    )
                else:
                    kirim_notifikasi(
                        cursor,
                        lb['id_mahasiswa'],
                        "Logbook KP Ditolak",
                        f"{nama_dosen} menolak logbook bimbingan tanggal {tgl_str}. Silakan periksa kembali.",
                        kategori="revisi",
                        link="/mahasiswa/logbook"
                    )
            conn.commit()
        flash(request, "Status logbook bimbingan KP berhasil diperbarui.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui logbook: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/logbook', status_code=303)


@router.get("/dosen/jadwal_menguji", name="dosen_jadwal_menguji")
async def dosen_jadwal_menguji_get(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT ps.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       p.judul_kp, p.topik_kp AS tempat_kp, pb.nama AS nama_pembimbing
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                LEFT JOIN pengajuan_pembimbing p ON p.id_mahasiswa = ps.id_mahasiswa AND p.status_final = 'accepted'
                LEFT JOIN users pb ON pb.id = ({pembimbing_expr})
                WHERE ps.id_penguji = %s AND ps.status_verifikasi = 'verified'
                ORDER BY ps.tanggal_sidang ASC, ps.waktu_sidang ASC
            """, (dosen_id,))
            jadwal_list = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_jadwal_menguji.html',
        context={
            'jadwal_list': jadwal_list,
            **counts
        }
    )


@router.post("/dosen/jadwal_menguji/nilai/{id_sidang}")
async def dosen_input_nilai_kp(
    request: Request,
    id_sidang: int,
    nilai_akhir: str = Form(...),
    catatan_revisi: str = Form("")
):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    clean_nilai = nilai_akhir.strip().upper()
    if not clean_nilai:
        flash(request, "Nilai sidang KP tidak boleh kosong.", "danger")
        return RedirectResponse(url='/dosen/jadwal_menguji', status_code=303)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pembimbing_expr = _get_pembimbing_aktif_expr("p")
            cursor.execute(f"""
                SELECT ps.id_sidang, ps.id_mahasiswa, ps.nilai_akhir,
                       ({pembimbing_expr}) AS id_pembimbing_aktif
                FROM pendaftaran_sidang ps
                LEFT JOIN pengajuan_pembimbing p ON p.id_mahasiswa = ps.id_mahasiswa AND p.status_final = 'accepted'
                WHERE ps.id_sidang = %s AND ps.id_penguji = %s
            """, (id_sidang, dosen_id))
            sidang = cursor.fetchone()
            if not sidang:
                flash(request, "Data sidang tidak ditemukan atau Anda bukan penguji.", "danger")
                return RedirectResponse(url='/dosen/jadwal_menguji', status_code=303)

            sudah_dinilai_sebelumnya = bool(sidang.get('nilai_akhir') and str(sidang['nilai_akhir']).strip())

            cursor.execute("""
                UPDATE pendaftaran_sidang
                SET nilai_akhir = %s, catatan_revisi = %s
                WHERE id_sidang = %s
            """, (clean_nilai, catatan_revisi.strip() or None, id_sidang))

            if not sudah_dinilai_sebelumnya and sidang.get('id_pembimbing_aktif'):
                cursor.execute("""
                    UPDATE dosen
                    SET kuota_terpakai = GREATEST(0, kuota_terpakai - 1)
                    WHERE id_dosen = %s
                """, (sidang['id_pembimbing_aktif'],))

            kirim_notifikasi(
                cursor,
                sidang['id_mahasiswa'],
                "Nilai Sidang KP Terbit",
                f"Nilai akhir sidang KP Anda ({clean_nilai}) telah diinput oleh dosen penguji.",
                kategori="acc",
                link="/mahasiswa/sidang"
            )

            conn.commit()
        flash(request, "Nilai sidang KP berhasil disimpan.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan nilai sidang KP: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/jadwal_menguji', status_code=303)


@router.get("/dosen/arsip", name="dosen_arsip")
async def dosen_arsip_get(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT p.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       ps.nilai_akhir, ps.tanggal_sidang
                FROM pengajuan_pembimbing p
                JOIN users u ON p.id_mahasiswa = u.id
                JOIN pendaftaran_sidang ps ON ps.id_mahasiswa = p.id_mahasiswa
                WHERE ({pembimbing_expr}) = %s
                  AND p.status_final = 'accepted'
                  AND ps.nilai_akhir IS NOT NULL
                  AND TRIM(ps.nilai_akhir) != ''
                ORDER BY ps.tanggal_sidang DESC
            """, (dosen_id,))
            arsip_kp = cursor.fetchall()

            cursor.execute("""
                SELECT pt.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       CASE WHEN pt.id_dosen_p1 = %s THEN 'Pembimbing 1' ELSE 'Pembimbing 2' END AS peran_pembimbing
                FROM pengajuan_ta pt
                JOIN users u ON pt.id_mahasiswa = u.id
                WHERE (pt.id_dosen_p1 = %s OR pt.id_dosen_p2 = %s)
                  AND pt.status_ta = 'lulus'
                ORDER BY pt.id_pengajuan DESC
            """, (dosen_id, dosen_id, dosen_id))
            arsip_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_arsip.html',
        context={
            'arsip_kp': arsip_kp,
            'arsip_ta': arsip_ta,
            **counts
        }
    )