from fastapi import APIRouter, Request, Form
from fastapi.responses import RedirectResponse

from core.database import get_db_connection, ensure_ta_schedule_columns, catat_audit_log, kirim_notifikasi
from core.templates import templates, flash
from utils.security import require_role
from utils.akademik import cek_bentrok_jadwal_sidang
from routers.admin import _get_admin_sidebar_counts

router = APIRouter(prefix="/admin/ta", tags=["Admin TA"])


@router.get("/sempro", name="admin_ta_sempro")
async def admin_ta_sempro_get(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            ensure_ta_schedule_columns(cursor)
            sidebar_counts = _get_admin_sidebar_counts(cursor)

            cursor.execute("""
                SELECT st.*, pt.judul_ta, pt.id_dosen_p1, pt.id_dosen_p2,
                       u.nama AS nama_mahasiswa, u.username AS npm,
                       u1.nama AS nama_p1, u2.nama AS nama_p2
                FROM sidang_ta st
                JOIN pengajuan_ta pt ON st.id_pengajuan_ta = pt.id_pengajuan
                JOIN users u ON st.id_mahasiswa = u.id
                LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                WHERE st.jenis_sidang = 'sempro'
                ORDER BY (st.status_verifikasi = 'pending') DESC, st.id_sidang_ta DESC
            """)
            sempro_list = cursor.fetchall()

            cursor.execute("SELECT id, nama FROM users WHERE role = 'dosen' ORDER BY nama ASC")
            dosen_list = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_ta_sempro.html',
        context={
            'sempro_list': sempro_list,
            'dosen_list': dosen_list,
            **sidebar_counts
        }
    )


@router.get("/sidang", name="admin_ta_sidang")
async def admin_ta_sidang_get(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            ensure_ta_schedule_columns(cursor)
            sidebar_counts = _get_admin_sidebar_counts(cursor)

            cursor.execute("""
                SELECT st.*, pt.judul_ta, pt.id_dosen_p1, pt.id_dosen_p2,
                       pt.nilai_akhir_angka, pt.nilai_akhir_huruf, pt.status_ta,
                       u.nama AS nama_mahasiswa, u.username AS npm,
                       u1.nama AS nama_p1, u2.nama AS nama_p2
                FROM sidang_ta st
                JOIN pengajuan_ta pt ON st.id_pengajuan_ta = pt.id_pengajuan
                JOIN users u ON st.id_mahasiswa = u.id
                LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                WHERE st.jenis_sidang = 'akhir'
                ORDER BY (st.status_verifikasi = 'pending') DESC, st.id_sidang_ta DESC
            """)
            sidang_ta_list = cursor.fetchall()

            cursor.execute("SELECT id, nama FROM users WHERE role = 'dosen' ORDER BY nama ASC")
            dosen_list = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_ta_sidang.html',
        context={
            'sidang_ta_list': sidang_ta_list,
            'dosen_list': dosen_list,
            **sidebar_counts
        }
    )


@router.post("/verifikasi/{id_sidang_ta}")
async def admin_ta_verifikasi_sidang(
    request: Request,
    id_sidang_ta: int,
    status_verifikasi: str = Form(...),
    tanggal_sidang: str = Form(""),
    waktu_sidang: str = Form(""),
    ruangan: str = Form(""),
    id_penguji_1: str = Form(""),
    id_penguji_2: str = Form(""),
    catatan_admin: str = Form("")
):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    pg1_id = int(id_penguji_1) if id_penguji_1 and id_penguji_1.isdigit() else None
    pg2_id = int(id_penguji_2) if id_penguji_2 and id_penguji_2.isdigit() else None

    conn = get_db_connection()
    redirect_url = '/admin/ta/sempro'
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT st.*, pt.id_dosen_p1, pt.id_dosen_p2, u.nama AS nama_mhs
                FROM sidang_ta st
                JOIN pengajuan_ta pt ON st.id_pengajuan_ta = pt.id_pengajuan
                JOIN users u ON st.id_mahasiswa = u.id
                WHERE st.id_sidang_ta = %s
            """, (id_sidang_ta,))
            st = cursor.fetchone()
            if not st:
                flash(request, "Data pendaftaran sidang TA tidak ditemukan.", "danger")
                return RedirectResponse(url=redirect_url, status_code=303)

            redirect_url = '/admin/ta/sidang' if st['jenis_sidang'] == 'akhir' else '/admin/ta/sempro'
            jenis_label = st['jenis_sidang'].upper()

            if status_verifikasi == 'verified':
                if not tanggal_sidang or not waktu_sidang or not ruangan.strip() or not pg1_id:
                    flash(request, "Tanggal, waktu, ruangan, dan Penguji 1 wajib diisi!", "danger")
                    return RedirectResponse(url=redirect_url, status_code=303)

                if pg2_id and pg1_id == pg2_id:
                    flash(request, "Penguji 1 dan Penguji 2 tidak boleh dosen yang sama!", "danger")
                    return RedirectResponse(url=redirect_url, status_code=303)

                pembimbing_ids = [d for d in (st.get('id_dosen_p1'), st.get('id_dosen_p2')) if d]
                if pg1_id in pembimbing_ids or (pg2_id and pg2_id in pembimbing_ids):
                    flash(request, "Dosen penguji tidak boleh berasal dari dosen pembimbing mahasiswa tersebut!", "danger")
                    return RedirectResponse(url=redirect_url, status_code=303)

                tim_dosen = list(set(pembimbing_ids + [d for d in (pg1_id, pg2_id) if d]))
                bentrok = cek_bentrok_jadwal_sidang(
                    cursor=cursor,
                    tanggal_sidang=tanggal_sidang,
                    waktu_sidang=waktu_sidang,
                    ruangan=ruangan.strip(),
                    dosen_ids=tim_dosen,
                    exclude_ta_id=id_sidang_ta
                )
                if bentrok:
                    flash(request, bentrok, "danger")
                    return RedirectResponse(url=redirect_url, status_code=303)

                cursor.execute("""
                    UPDATE sidang_ta
                    SET status_verifikasi = 'verified',
                        tanggal_sidang = %s,
                        waktu_sidang = %s,
                        ruangan = %s,
                        catatan_admin = %s
                    WHERE id_sidang_ta = %s
                """, (tanggal_sidang, waktu_sidang, ruangan.strip(), catatan_admin.strip() or None, id_sidang_ta))

                # Bangun ulang anggota tim penilai (P1, P2 jika ada, Penguji 1, Penguji 2 jika ada)
                cursor.execute("DELETE FROM penilaian_sidang_ta WHERE id_sidang_ta = %s", (id_sidang_ta,))
                anggota_tim = [(st['id_dosen_p1'], 'pembimbing_1')]
                if st.get('id_dosen_p2'):
                    anggota_tim.append((st['id_dosen_p2'], 'pembimbing_2'))
                anggota_tim.append((pg1_id, 'penguji_1'))
                if pg2_id:
                    anggota_tim.append((pg2_id, 'penguji_2'))

                for dosen_id, peran in anggota_tim:
                    cursor.execute("""
                        INSERT INTO penilaian_sidang_ta (id_sidang_ta, id_dosen, peran)
                        VALUES (%s, %s, %s)
                    """, (id_sidang_ta, dosen_id, peran))

                new_status_ta = 'terjadwal_sidang' if st['jenis_sidang'] == 'akhir' else 'terjadwal_sempro'
                cursor.execute("""
                    UPDATE pengajuan_ta
                    SET status_ta = %s
                    WHERE id_pengajuan = %s
                """, (new_status_ta, st['id_pengajuan_ta']))

                catat_audit_log(cursor, request, f"Menjadwalkan {jenis_label} TA {st['nama_mhs']}")
                kirim_notifikasi(
                    cursor,
                    st['id_mahasiswa'],
                    f"Jadwal {jenis_label} TA Terbit",
                    f"{jenis_label} TA dijadwalkan pada {tanggal_sidang} pukul {waktu_sidang} di {ruangan.strip()}.",
                    kategori="jadwal",
                    link="/mahasiswa/ta/pengajuan"
                )
                flash(request, f"Jadwal {jenis_label} TA untuk {st['nama_mhs']} berhasil ditetapkan.", "success")
            else:
                alasan_tolak = catatan_admin.strip() or "Berkas pendaftaran perlu diperbaiki."
                cursor.execute("""
                    UPDATE sidang_ta
                    SET status_verifikasi = 'rejected', catatan_admin = %s
                    WHERE id_sidang_ta = %s
                """, (alasan_tolak, id_sidang_ta))
                catat_audit_log(cursor, request, f"Menolak berkas {jenis_label} TA {st['nama_mhs']}")
                kirim_notifikasi(
                    cursor,
                    st['id_mahasiswa'],
                    f"Berkas {jenis_label} TA Perlu Revisi",
                    alasan_tolak,
                    kategori="revisi",
                    link="/mahasiswa/ta/pengajuan"
                )
                flash(request, f"Berkas {jenis_label} TA ditandai perlu revisi.", "info")

            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memverifikasi sidang TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url=redirect_url, status_code=303)