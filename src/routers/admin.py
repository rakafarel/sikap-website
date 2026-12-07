import io
import csv
from datetime import datetime
from fastapi import APIRouter, Request, Form
from fastapi.responses import RedirectResponse, StreamingResponse

from core.database import get_db_connection, get_pengaturan_sistem, catat_audit_log
from core.templates import templates, flash
from utils.security import require_role, generate_password_hash
from utils.files import hitung_ukuran_uploads
from utils.akademik import cek_bentrok_jadwal_sidang
from core.database import get_db_connection, get_pengaturan_sistem, catat_audit_log, kirim_notifikasi

router = APIRouter(tags=["Admin KP & Infrastruktur"])


def _get_admin_sidebar_counts(cursor) -> dict:
    """Ambil jumlah antrean verifikasi sidang KP & TA untuk badge sidebar admin."""
    cursor.execute("SELECT * FROM pendaftaran_sidang WHERE status_verifikasi = 'pending'")
    pendaftaran = cursor.fetchall()

    try:
        cursor.execute("SELECT * FROM sidang_ta WHERE status_verifikasi = 'pending'")
        pendaftaran_ta = cursor.fetchall()
    except Exception:
        pendaftaran_ta = []

    return {
        'pendaftaran': pendaftaran,
        'pendaftaran_ta': pendaftaran_ta,
    }


def _get_pembimbing_aktif_expr(alias: str = "p") -> str:
    return f"""
        CASE
            WHEN {alias}.status_p1 = 'accepted' THEN {alias}.id_dosen_p1
            WHEN {alias}.status_p2 = 'accepted' THEN {alias}.id_dosen_p2
            WHEN {alias}.status_p3 = 'accepted' THEN {alias}.id_dosen_p3
            ELSE {alias}.id_dosen_p1
        END
    """


@router.get("/dashboard/admin", name="dashboard_admin")
async def dashboard_admin(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pengaturan = get_pengaturan_sistem(cursor)
            sidebar_counts = _get_admin_sidebar_counts(cursor)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")

            cursor.execute(f"""
                SELECT ps.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       p.judul_kp, p.topik_kp AS tempat_kp,
                       ({pembimbing_expr}) AS id_dosen_pilihan,
                       pb.nama AS nama_pembimbing, pg.nama AS nama_penguji
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                LEFT JOIN pengajuan_pembimbing p ON p.id_mahasiswa = ps.id_mahasiswa AND p.status_final = 'accepted'
                LEFT JOIN users pb ON pb.id = ({pembimbing_expr})
                LEFT JOIN users pg ON ps.id_penguji = pg.id
                ORDER BY (ps.status_verifikasi = 'pending') DESC, ps.id_sidang DESC
            """)
            semua_sidang = cursor.fetchall()

            cursor.execute("""
                SELECT u.id, u.nama, d.max_kuota, d.kuota_terpakai, d.max_kuota_ta, d.kuota_terpakai_ta
                FROM users u
                JOIN dosen d ON u.id = d.id_dosen
                WHERE u.role = 'dosen'
                ORDER BY u.nama ASC
            """)
            dosen_list = cursor.fetchall()

            cursor.execute("SELECT COUNT(*) AS total FROM users WHERE role = 'mahasiswa'")
            total_mhs = int(cursor.fetchone()['total'])

            cursor.execute("SELECT COUNT(*) AS total FROM users WHERE role = 'dosen'")
            total_dosen = int(cursor.fetchone()['total'])

            try:
                cursor.execute("SELECT * FROM audit_log ORDER BY id_log DESC LIMIT 15")
                audit_logs = cursor.fetchall()
            except Exception:
                audit_logs = []
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dashboard_admin.html',
        context={
            'pengaturan': pengaturan,
            'semua_sidang': semua_sidang,
            'dosen_list': dosen_list,
            'total_mhs': total_mhs,
            'total_dosen': total_dosen,
            'ukuran_uploads': hitung_ukuran_uploads(),
            'audit_logs': audit_logs,
            **sidebar_counts
        }
    )


@router.post("/admin/verifikasi_sidang/{id_sidang}")
async def admin_verifikasi_sidang(
    request: Request,
    id_sidang: int,
    status_verifikasi: str = Form(...),
    tanggal_sidang: str = Form(""),
    waktu_sidang: str = Form(""),
    ruangan: str = Form(""),
    id_penguji: str = Form(""),
    catatan_admin: str = Form("")
):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    penguji_id = int(id_penguji) if id_penguji and id_penguji.isdigit() else None
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pembimbing_expr = _get_pembimbing_aktif_expr("p")
            cursor.execute(f"""
                SELECT ps.*, u.nama AS nama_mhs, ({pembimbing_expr}) AS id_pembimbing_aktif
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                LEFT JOIN pengajuan_pembimbing p ON p.id_mahasiswa = ps.id_mahasiswa AND p.status_final = 'accepted'
                WHERE ps.id_sidang = %s
            """, (id_sidang,))
            sidang = cursor.fetchone()
            if not sidang:
                flash(request, "Data pendaftaran sidang KP tidak ditemukan.", "danger")
                return RedirectResponse(url='/dashboard/admin', status_code=303)

            if status_verifikasi == 'verified':
                if not tanggal_sidang or not waktu_sidang or not ruangan.strip() or not penguji_id:
                    flash(request, "Tanggal, waktu, ruangan, dan dosen penguji wajib diisi saat menyetujui sidang KP!", "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                if sidang.get('id_pembimbing_aktif') and int(sidang['id_pembimbing_aktif']) == penguji_id:
                    flash(request, "Dosen penguji tidak boleh sama dengan dosen pembimbing KP mahasiswa!", "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                bentrok = cek_bentrok_jadwal_sidang(
                    cursor=cursor,
                    tanggal_sidang=tanggal_sidang,
                    waktu_sidang=waktu_sidang,
                    ruangan=ruangan.strip(),
                    dosen_ids=[penguji_id],
                    exclude_kp_id=id_sidang
                )
                if bentrok:
                    flash(request, bentrok, "danger")
                    return RedirectResponse(url='/dashboard/admin', status_code=303)

                cursor.execute("""
                    UPDATE pendaftaran_sidang
                    SET status_verifikasi = 'verified',
                        tanggal_sidang = %s,
                        waktu_sidang = %s,
                        ruangan = %s,
                        id_penguji = %s,
                        catatan_admin = %s
                    WHERE id_sidang = %s
                """, (
                    tanggal_sidang,
                    waktu_sidang,
                    ruangan.strip(),
                    penguji_id,
                    catatan_admin.strip() or None,
                    id_sidang
                ))
                catat_audit_log(cursor, request, f"Menetapkan jadwal Sidang KP {sidang['nama_mhs']} ({tanggal_sidang} {waktu_sidang} @ {ruangan.strip()})")
                kirim_notifikasi(
                    cursor,
                    sidang['id_mahasiswa'],
                    "Jadwal Sidang KP Terbit",
                    f"Sidang KP dijadwalkan pada {tanggal_sidang} pukul {waktu_sidang} di {ruangan.strip()}.",
                    kategori="jadwal",
                    link="/mahasiswa/sidang"
                )
                flash(request, f"Jadwal Sidang KP untuk {sidang['nama_mhs']} berhasil ditetapkan.", "success")
            else:
                alasan_tolak = catatan_admin.strip() or "Berkas perlu diperbaiki."
                cursor.execute("""
                    UPDATE pendaftaran_sidang
                    SET status_verifikasi = 'rejected', catatan_admin = %s
                    WHERE id_sidang = %s
                """, (alasan_tolak, id_sidang))
                catat_audit_log(cursor, request, f"Menolak/revisi berkas Sidang KP {sidang['nama_mhs']}")
                kirim_notifikasi(
                    cursor,
                    sidang['id_mahasiswa'],
                    "Berkas Sidang KP Perlu Revisi",
                    alasan_tolak,
                    kategori="revisi",
                    link="/mahasiswa/sidang"
                )
                flash(request, f"Berkas Sidang KP {sidang['nama_mhs']} ditandai perlu revisi.", "info")

            conn.commit()
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memverifikasi sidang KP: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@router.get("/admin/kuota_dosen", name="admin_kuota_dosen")
async def admin_kuota_dosen_get(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sidebar_counts = _get_admin_sidebar_counts(cursor)
            cursor.execute("""
                SELECT u.id, u.username, u.nama, d.max_kuota, d.kuota_terpakai,
                       COALESCE(d.max_kuota_ta, 4) AS max_kuota_ta,
                       COALESCE(d.kuota_terpakai_ta, 0) AS kuota_terpakai_ta
                FROM users u
                JOIN dosen d ON u.id = d.id_dosen
                WHERE u.role = 'dosen'
                ORDER BY u.nama ASC
            """)
            dosen_list = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_kuota_dosen.html',
        context={
            'dosen_list': dosen_list,
            **sidebar_counts
        }
    )


@router.post("/admin/kuota_dosen")
async def admin_kuota_dosen_post(
    request: Request,
    id_dosen: int = Form(...),
    max_kuota: int = Form(...),
    max_kuota_ta: int = Form(4)
):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE dosen
                SET max_kuota = %s, max_kuota_ta = %s
                WHERE id_dosen = %s
            """, (max(0, max_kuota), max(0, max_kuota_ta), id_dosen))
            catat_audit_log(cursor, request, f"Memperbarui kuota dosen ID {id_dosen} (KP={max_kuota}, TA={max_kuota_ta})")
            conn.commit()
        flash(request, "Kuota pembimbing dosen berhasil diperbarui.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui kuota dosen: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/kuota_dosen', status_code=303)


@router.get("/admin/mahasiswa", name="admin_mahasiswa")
async def admin_mahasiswa_get(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sidebar_counts = _get_admin_sidebar_counts(cursor)
            pembimbing_expr = _get_pembimbing_aktif_expr("p")
            cursor.execute(f"""
                SELECT u.id, u.username AS npm, u.nama,
                       p.judul_kp, p.topik_kp AS tempat_kp, p.status_final AS status_kp,
                       d1.nama AS pembimbing_kp,
                       ps.nilai_akhir AS nilai_kp,
                       pt.judul_ta, pt.status_ta
                FROM users u
                LEFT JOIN pengajuan_pembimbing p ON p.id_pengajuan = (
                    SELECT MAX(id_pengajuan) FROM pengajuan_pembimbing WHERE id_mahasiswa = u.id
                )
                LEFT JOIN users d1 ON d1.id = ({pembimbing_expr})
                LEFT JOIN pendaftaran_sidang ps ON ps.id_sidang = (
                    SELECT MAX(id_sidang) FROM pendaftaran_sidang WHERE id_mahasiswa = u.id
                )
                LEFT JOIN pengajuan_ta pt ON pt.id_pengajuan = (
                    SELECT MAX(id_pengajuan) FROM pengajuan_ta WHERE id_mahasiswa = u.id
                )
                WHERE u.role = 'mahasiswa'
                ORDER BY u.username ASC
            """)
            mahasiswa_list = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_mahasiswa.html',
        context={
            'mahasiswa_list': mahasiswa_list,
            **sidebar_counts
        }
    )


@router.get("/admin/akun", name="admin_akun")
async def admin_akun_get(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sidebar_counts = _get_admin_sidebar_counts(cursor)
            cursor.execute("SELECT id, username, nama, email, no_hp, role FROM users ORDER BY role ASC, username ASC")
            users_list = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_akun.html',
        context={
            'users_list': users_list,
            **sidebar_counts
        }
    )


@router.post("/admin/akun/reset-password/{user_id}")
async def admin_reset_password(
    request: Request,
    user_id: int,
    new_password: str = Form("123456")
):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    clean_pw = new_password.strip() or "123456"
    hashed = generate_password_hash(clean_pw)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT username, nama FROM users WHERE id = %s", (user_id,))
            target = cursor.fetchone()
            if not target:
                flash(request, "Akun pengguna tidak ditemukan.", "danger")
                return RedirectResponse(url='/admin/akun', status_code=303)

            cursor.execute("UPDATE users SET password = %s WHERE id = %s", (hashed, user_id))
            catat_audit_log(cursor, request, f"Mereset sandi akun {target['username']} ({target['nama']})")
            conn.commit()
        flash(request, f"Password akun {target['username']} berhasil direset.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal mereset password: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/akun', status_code=303)


@router.post("/admin/pengaturan")
async def admin_update_pengaturan(
    request: Request,
    periode_akademik: str = Form("2026/2027 Ganjil"),
    nama_kaprodi: str = Form(""),
    nip_kaprodi: str = Form(""),
    gate_kp: str = Form("0"),
    gate_sidang_kp: str = Form("0"),
    gate_ta: str = Form("0")
):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO pengaturan_sistem (id, periode_akademik, nama_kaprodi, nip_kaprodi, gate_kp, gate_sidang_kp, gate_ta)
                VALUES (1, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    periode_akademik = VALUES(periode_akademik),
                    nama_kaprodi = VALUES(nama_kaprodi),
                    nip_kaprodi = VALUES(nip_kaprodi),
                    gate_kp = VALUES(gate_kp),
                    gate_sidang_kp = VALUES(gate_sidang_kp),
                    gate_ta = VALUES(gate_ta)
            """, (
                periode_akademik.strip(),
                nama_kaprodi.strip() or None,
                nip_kaprodi.strip() or None,
                1 if gate_kp == '1' else 0,
                1 if gate_sidang_kp == '1' else 0,
                1 if gate_ta == '1' else 0
            ))
            catat_audit_log(cursor, request, f"Memperbarui pengaturan periode {periode_akademik.strip()}")
            conn.commit()
        flash(request, "Pengaturan periode & saklar portal berhasil disimpan.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan pengaturan: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dashboard/admin', status_code=303)


@router.get("/admin/export/sidang-kp")
async def admin_export_sidang_kp(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            pembimbing_expr = _get_pembimbing_aktif_expr("p")
            cursor.execute(f"""
                SELECT u.username AS npm, u.nama AS nama_mahasiswa, p.judul_kp, p.topik_kp AS tempat_kp,
                       pb.nama AS pembimbing, pg.nama AS penguji,
                       ps.tanggal_sidang, ps.waktu_sidang, ps.ruangan, ps.nilai_akhir
                FROM pendaftaran_sidang ps
                JOIN users u ON ps.id_mahasiswa = u.id
                LEFT JOIN pengajuan_pembimbing p ON p.id_mahasiswa = ps.id_mahasiswa AND p.status_final = 'accepted'
                LEFT JOIN users pb ON pb.id = ({pembimbing_expr})
                LEFT JOIN users pg ON ps.id_penguji = pg.id
                ORDER BY ps.tanggal_sidang DESC
            """)
            rows = cursor.fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['NPM', 'Nama Mahasiswa', 'Judul KP', 'Topik / Instansi', 'Pembimbing', 'Penguji', 'Tanggal', 'Waktu', 'Ruangan', 'Nilai Akhir'])
    for r in rows:
        writer.writerow([
            r.get('npm'), r.get('nama_mahasiswa'), r.get('judul_kp'), r.get('tempat_kp'),
            r.get('pembimbing'), r.get('penguji'), r.get('tanggal_sidang'),
            r.get('waktu_sidang'), r.get('ruangan'), r.get('nilai_akhir')
        ])

    output.seek(0)
    filename = f"rekap_sidang_kp_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.get("/admin/instansi", name="admin_instansi")
async def admin_instansi_get(request: Request):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            sidebar_counts = _get_admin_sidebar_counts(cursor)
            try:
                cursor.execute("SELECT * FROM master_instansi ORDER BY nama_instansi ASC")
                instansi_list = cursor.fetchall()
            except Exception:
                instansi_list = []
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='admin_instansi.html',
        context={
            'instansi_list': instansi_list,
            **sidebar_counts
        }
    )


@router.post("/admin/instansi")
async def admin_instansi_post(
    request: Request,
    nama_instansi: str = Form(...),
    alamat: str = Form(""),
    kontak: str = Form("")
):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS master_instansi (
                    id_instansi INT(11) NOT NULL AUTO_INCREMENT PRIMARY KEY,
                    nama_instansi VARCHAR(150) NOT NULL,
                    alamat TEXT DEFAULT NULL,
                    kontak VARCHAR(100) DEFAULT NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            cursor.execute("""
                INSERT INTO master_instansi (nama_instansi, alamat, kontak)
                VALUES (%s, %s, %s)
            """, (nama_instansi.strip(), alamat.strip() or None, kontak.strip() or None))
            catat_audit_log(cursor, request, f"Menambahkan instansi KP: {nama_instansi.strip()}")
            conn.commit()
        flash(request, "Data instansi mitra KP berhasil ditambahkan.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menambahkan instansi: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/instansi', status_code=303)


@router.post("/admin/instansi/hapus/{id_instansi}")
async def admin_instansi_hapus(request: Request, id_instansi: int):
    guard = require_role(request, ('admin', 'kaprodi'))
    if guard:
        return guard

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("DELETE FROM master_instansi WHERE id_instansi = %s", (id_instansi,))
            catat_audit_log(cursor, request, f"Menghapus instansi KP ID {id_instansi}")
            conn.commit()
        flash(request, "Data instansi berhasil dihapus.", "info")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menghapus instansi: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/admin/instansi', status_code=303)