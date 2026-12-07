from fastapi import APIRouter, Request, Form
from fastapi.responses import RedirectResponse

from core.database import get_db_connection, ensure_ta_schedule_columns, kirim_notifikasi
from core.templates import templates, flash
from utils.security import require_role
from utils.akademik import sinkronisasi_status_ta, konversi_nilai_huruf
from routers.dosen import _get_dosen_sidebar_counts

router = APIRouter(prefix="/dosen/ta", tags=["Dosen TA"])


@router.get("", name="dosen_ta")
async def dosen_ta_get(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            ensure_ta_schedule_columns(cursor)
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)

            cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (dosen_id,))
            dosen_info = cursor.fetchone()

            cursor.execute("""
                SELECT pt.*, u.nama AS nama_mahasiswa, u.username AS npm,
                       u1.nama AS nama_p1, u2.nama AS nama_p2, u3.nama AS nama_p3
                FROM pengajuan_ta pt
                JOIN users u ON pt.id_mahasiswa = u.id
                LEFT JOIN users u1 ON pt.id_dosen_p1 = u1.id
                LEFT JOIN users u2 ON pt.id_dosen_p2 = u2.id
                LEFT JOIN users u3 ON pt.id_dosen_p3 = u3.id
                WHERE pt.id_dosen_p1 = %s OR pt.id_dosen_p2 = %s
                ORDER BY (pt.status_final = 'pending') DESC, pt.id_pengajuan DESC
            """, (dosen_id, dosen_id))
            daftar_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_ta.html',
        context={
            'dosen_info': dosen_info,
            'daftar_ta': daftar_ta,
            **counts
        }
    )


@router.post("/aksi/{id_pengajuan}/{aksi}")
async def dosen_ta_aksi_pengajuan(request: Request, id_pengajuan: int, aksi: str):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    if aksi not in ('terima', 'tolak'):
        flash(request, "Aksi tidak valid.", "danger")
        return RedirectResponse(url='/dosen/ta', status_code=303)

    dosen_id = request.session['user_id']
    nama_dosen = request.session.get('nama') or 'Dosen Pembimbing'
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s", (id_pengajuan,))
            ta = cursor.fetchone()
            if not ta:
                flash(request, "Data pengajuan TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            is_p1 = (ta['id_dosen_p1'] == dosen_id)
            is_p2 = (ta['id_dosen_p2'] == dosen_id)
            if not (is_p1 or is_p2):
                flash(request, "Anda tidak terdaftar sebagai pembimbing pada pengajuan TA ini.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            if aksi == 'terima':
                cursor.execute("SELECT * FROM dosen WHERE id_dosen = %s", (dosen_id,))
                d_row = cursor.fetchone()
                max_ta = int(d_row['max_kuota_ta']) if d_row and d_row.get('max_kuota_ta') is not None else 4
                used_ta = int(d_row['kuota_terpakai_ta']) if d_row and d_row.get('kuota_terpakai_ta') is not None else 0
                if used_ta >= max_ta:
                    flash(request, "Kuota bimbingan Tugas Akhir Anda sudah penuh!", "warning")
                    return RedirectResponse(url='/dosen/ta', status_code=303)

                if is_p1:
                    cursor.execute("UPDATE pengajuan_ta SET status_p1 = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))
                else:
                    cursor.execute("UPDATE pengajuan_ta SET status_p2 = 'accepted' WHERE id_pengajuan = %s", (id_pengajuan,))

                cursor.execute(
                    "UPDATE dosen SET kuota_terpakai_ta = COALESCE(kuota_terpakai_ta, 0) + 1 WHERE id_dosen = %s",
                    (dosen_id,)
                )

                cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s", (id_pengajuan,))
                updated_ta = cursor.fetchone()
                p1_ok = (updated_ta['status_p1'] == 'accepted')
                p2_ok = (not updated_ta.get('id_dosen_p2')) or (updated_ta['status_p2'] == 'accepted')
                if p1_ok and p2_ok:
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_final = 'accepted', status_ta = 'bimbingan_proposal'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                    kirim_notifikasi(
                        cursor,
                        ta['id_mahasiswa'],
                        "Pengajuan Pembimbing TA Aktif",
                        "Seluruh dosen pembimbing TA telah menyetujui pengajuan Anda. Bimbingan proposal kini terbuka.",
                        kategori="acc",
                        link="/mahasiswa/ta/logbook"
                    )
                else:
                    kirim_notifikasi(
                        cursor,
                        ta['id_mahasiswa'],
                        "Persetujuan Pembimbing TA",
                        f"{nama_dosen} menyetujui pengajuan pembimbing TA Anda.",
                        kategori="info",
                        link="/mahasiswa/ta/pengajuan"
                    )
                conn.commit()
                flash(request, "Pengajuan pembimbing Tugas Akhir berhasil disetujui.", "success")
            else:
                if is_p1:
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_p1 = 'rejected', status_final = 'rejected', status_ta = 'ditolak'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                else:
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_p2 = 'rejected', status_final = 'rejected', status_ta = 'ditolak'
                        WHERE id_pengajuan = %s
                    """, (id_pengajuan,))
                kirim_notifikasi(
                    cursor,
                    ta['id_mahasiswa'],
                    "Pengajuan Pembimbing TA Ditolak",
                    f"{nama_dosen} menolak pengajuan pembimbing Tugas Akhir Anda.",
                    kategori="revisi",
                    link="/mahasiswa/ta/pengajuan"
                )
                conn.commit()
                flash(request, "Pengajuan pembimbing Tugas Akhir telah ditolak.", "info")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memproses pengajuan TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/ta', status_code=303)


@router.post("/acc-tahap/{id_pengajuan}")
async def dosen_ta_acc_tahap(
    request: Request,
    id_pengajuan: int,
    jenis_acc: str = Form(...)
):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    nama_dosen = request.session.get('nama') or 'Dosen Pembimbing'
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM pengajuan_ta WHERE id_pengajuan = %s", (id_pengajuan,))
            ta = cursor.fetchone()
            if not ta:
                flash(request, "Data TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            is_p1 = (ta['id_dosen_p1'] == dosen_id)
            is_p2 = (ta['id_dosen_p2'] == dosen_id)
            if not (is_p1 or is_p2):
                flash(request, "Akses ditolak.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            if jenis_acc == 'sempro':
                col = 'acc_sempro_p1' if is_p1 else 'acc_sempro_p2'
            elif jenis_acc == 'sidang':
                col = 'acc_sidang_p1' if is_p1 else 'acc_sidang_p2'
            else:
                flash(request, "Jenis persetujuan tidak dikenali.", "danger")
                return RedirectResponse(url='/dosen/ta', status_code=303)

            cursor.execute(f"UPDATE pengajuan_ta SET {col} = 1 WHERE id_pengajuan = %s", (id_pengajuan,))
            sinkronisasi_status_ta(cursor, id_pengajuan)
            kirim_notifikasi(
                cursor,
                ta['id_mahasiswa'],
                f"ACC Layak {jenis_acc.upper()} TA",
                f"{nama_dosen} memberikan persetujuan layak {jenis_acc.upper()} Tugas Akhir Anda.",
                kategori="acc",
                link="/mahasiswa/ta/pengajuan"
            )
            conn.commit()
        flash(request, f"Persetujuan layak {jenis_acc.upper()} berhasil dicatat.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal mencatat persetujuan: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/ta', status_code=303)


@router.get("/logbook", name="dosen_ta_logbook")
async def dosen_ta_logbook_get(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)

            cursor.execute("""
                SELECT lt.*, u.nama AS nama_mahasiswa, u.username AS npm, pt.judul_ta
                FROM logbook_ta lt
                JOIN users u ON lt.id_mahasiswa = u.id
                JOIN pengajuan_ta pt ON lt.id_pengajuan_ta = pt.id_pengajuan
                WHERE lt.id_dosen_tujuan = %s
                ORDER BY (lt.status_acc = 'pending') DESC, lt.tanggal_bimbingan DESC, lt.id_logbook DESC
            """, (dosen_id,))
            logbooks_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_ta_logbook.html',
        context={
            'logbooks_ta': logbooks_ta,
            **counts
        }
    )


@router.post("/logbook/acc/{id_logbook}")
async def dosen_ta_logbook_acc(
    request: Request,
    id_logbook: int,
    status_acc: str = Form("approved"),
    catatan_dosen: str = Form("")
):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    nama_dosen = request.session.get('nama') or 'Dosen Pembimbing'
    clean_status = status_acc if status_acc in ('approved', 'rejected') else 'approved'

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id_pengajuan_ta, id_mahasiswa, tahap FROM logbook_ta
                WHERE id_logbook = %s AND id_dosen_tujuan = %s
            """, (id_logbook, dosen_id))
            lb = cursor.fetchone()
            if not lb:
                flash(request, "Logbook TA tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta/logbook', status_code=303)

            cursor.execute("""
                UPDATE logbook_ta
                SET status_acc = %s, catatan_dosen = %s
                WHERE id_logbook = %s
            """, (clean_status, catatan_dosen.strip() or None, id_logbook))

            sinkronisasi_status_ta(cursor, lb['id_pengajuan_ta'])

            if clean_status == 'approved':
                kirim_notifikasi(
                    cursor,
                    lb['id_mahasiswa'],
                    "Logbook TA Disetujui",
                    f"{nama_dosen} menyetujui logbook bimbingan TA ({lb['tahap']}).",
                    kategori="acc",
                    link="/mahasiswa/ta/logbook"
                )
            else:
                kirim_notifikasi(
                    cursor,
                    lb['id_mahasiswa'],
                    "Logbook TA Perlu Revisi",
                    catatan_dosen.strip() or f"{nama_dosen} meminta perbaikan pada logbook TA Anda.",
                    kategori="revisi",
                    link="/mahasiswa/ta/logbook"
                )
            conn.commit()
        flash(request, "Status logbook Tugas Akhir berhasil diperbarui.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal memperbarui logbook TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/ta/logbook', status_code=303)


@router.get("/menguji", name="dosen_ta_menguji")
async def dosen_ta_menguji_get(request: Request):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            counts = _get_dosen_sidebar_counts(cursor, dosen_id)

            cursor.execute("""
                SELECT pn.*, st.jenis_sidang, st.tanggal_sidang, st.waktu_sidang, st.ruangan,
                       st.file_naskah, st.file_revisi_final, st.hasil_sidang,
                       pt.id_pengajuan AS id_pengajuan_ta, pt.judul_ta, pt.status_ta,
                       u.nama AS nama_mahasiswa, u.username AS npm
                FROM penilaian_sidang_ta pn
                JOIN sidang_ta st ON pn.id_sidang_ta = st.id_sidang_ta
                JOIN pengajuan_ta pt ON st.id_pengajuan_ta = pt.id_pengajuan
                JOIN users u ON st.id_mahasiswa = u.id
                WHERE pn.id_dosen = %s AND st.status_verifikasi = 'verified'
                ORDER BY st.tanggal_sidang ASC, st.waktu_sidang ASC
            """, (dosen_id,))
            jadwal_menguji_ta = cursor.fetchall()
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name='dosen_ta_menguji.html',
        context={
            'jadwal_menguji_ta': jadwal_menguji_ta,
            **counts
        }
    )


@router.post("/menguji/nilai/{id_nilai}")
async def dosen_ta_submit_nilai(
    request: Request,
    id_nilai: int,
    nilai_presentasi: float = Form(...),
    nilai_materi: float = Form(...),
    nilai_produk: float = Form(...),
    catatan_revisi: str = Form(""),
    acc_revisi: str = Form("0")
):
    guard = require_role(request, ('dosen',))
    if guard:
        return guard

    dosen_id = request.session['user_id']
    nama_dosen = request.session.get('nama') or 'Dosen Penguji'
    for nilai_item in (nilai_presentasi, nilai_materi, nilai_produk):
        if nilai_item < 0 or nilai_item > 100:
            flash(request, "Rentang nilai komponen harus antara 0 sampai 100.", "danger")
            return RedirectResponse(url='/dosen/ta/menguji', status_code=303)

    nilai_total = round((nilai_presentasi + nilai_materi + nilai_produk) / 3.0, 2)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT pn.*, st.id_pengajuan_ta, st.jenis_sidang, st.id_mahasiswa,
                       pt.id_dosen_p1, pt.id_dosen_p2, pt.status_ta
                FROM penilaian_sidang_ta pn
                JOIN sidang_ta st ON pn.id_sidang_ta = st.id_sidang_ta
                JOIN pengajuan_ta pt ON st.id_pengajuan_ta = pt.id_pengajuan
                WHERE pn.id_nilai = %s AND pn.id_dosen = %s
            """, (id_nilai, dosen_id))
            pn = cursor.fetchone()
            if not pn:
                flash(request, "Data penilaian tidak ditemukan.", "danger")
                return RedirectResponse(url='/dosen/ta/menguji', status_code=303)

            is_acc_rev = 1 if acc_revisi == '1' else 0
            cursor.execute("""
                UPDATE penilaian_sidang_ta
                SET nilai_presentasi = %s,
                    nilai_materi = %s,
                    nilai_produk = %s,
                    nilai_total = %s,
                    catatan_revisi = %s,
                    acc_revisi = %s
                WHERE id_nilai = %s
            """, (
                nilai_presentasi,
                nilai_materi,
                nilai_produk,
                nilai_total,
                catatan_revisi.strip() or None,
                is_acc_rev,
                id_nilai
            ))

            cursor.execute("""
                SELECT COUNT(*) AS belum
                FROM penilaian_sidang_ta
                WHERE id_sidang_ta = %s AND nilai_total IS NULL
            """, (pn['id_sidang_ta'],))
            belum = int(cursor.fetchone()['belum'])

            jenis_label = pn['jenis_sidang'].upper()
            if belum == 0:
                cursor.execute("""
                    SELECT AVG(nilai_total) AS rata_rata
                    FROM penilaian_sidang_ta
                    WHERE id_sidang_ta = %s
                """, (pn['id_sidang_ta'],))
                rata = round(float(cursor.fetchone()['rata_rata']), 2)
                huruf = konversi_nilai_huruf(rata)
                lulus_ta = rata >= 55

                cursor.execute("""
                    UPDATE sidang_ta
                    SET hasil_sidang = %s
                    WHERE id_sidang_ta = %s
                """, ('lulus' if lulus_ta else 'mengulang', pn['id_sidang_ta']))

                if pn['jenis_sidang'] == 'sempro':
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET status_ta = 'bimbingan_akhir'
                        WHERE id_pengajuan = %s AND status_ta = 'terjadwal_sempro'
                    """, (pn['id_pengajuan_ta'],))
                else:
                    cursor.execute("""
                        UPDATE pengajuan_ta
                        SET nilai_akhir_angka = %s, nilai_akhir_huruf = %s, status_ta = 'lulus'
                        WHERE id_pengajuan = %s
                    """, (rata, huruf, pn['id_pengajuan_ta']))

                    if pn['status_ta'] != 'lulus':
                        cursor.execute(
                            "UPDATE dosen SET kuota_terpakai_ta = GREATEST(0, kuota_terpakai_ta - 1) WHERE id_dosen = %s",
                            (pn['id_dosen_p1'],)
                        )
                        if pn.get('id_dosen_p2'):
                            cursor.execute(
                                "UPDATE dosen SET kuota_terpakai_ta = GREATEST(0, kuota_terpakai_ta - 1) WHERE id_dosen = %s",
                                (pn['id_dosen_p2'],)
                            )

                kirim_notifikasi(
                    cursor,
                    pn['id_mahasiswa'],
                    f"Hasil Final {jenis_label} TA Terbit",
                    f"Seluruh tim penguji selesai menilai {jenis_label} TA Anda. Hasil: {'LULUS' if lulus_ta else 'MENGULANG'} ({rata} / {huruf}).",
                    kategori="acc" if lulus_ta else "revisi",
                    link="/mahasiswa/ta/pengajuan"
                )
            else:
                kirim_notifikasi(
                    cursor,
                    pn['id_mahasiswa'],
                    f"Penilaian {jenis_label} TA Diperbarui",
                    f"{nama_dosen} telah menginput nilai & catatan revisi {jenis_label} TA Anda.",
                    kategori="info",
                    link="/mahasiswa/ta/pengajuan"
                )

            conn.commit()
        flash(request, "Nilai & catatan revisi sidang Tugas Akhir berhasil disimpan.", "success")
    except Exception as e:
        conn.rollback()
        flash(request, f"Gagal menyimpan penilaian TA: {e}", "danger")
    finally:
        conn.close()

    return RedirectResponse(url='/dosen/ta/menguji', status_code=303)