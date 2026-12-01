import os
from dotenv import load_dotenv

# Mengarah ke folder src/
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PARENT_ENV = os.path.join(BASE_DIR, '..', '.env')

if os.path.exists(os.path.join(BASE_DIR, '.env')):
    load_dotenv(os.path.join(BASE_DIR, '.env'))
elif os.path.exists(PARENT_ENV):
    load_dotenv(PARENT_ENV)
else:
    load_dotenv()

SECRET_KEY = os.getenv('SECRET_KEY', 'default_secret_key')

# Konfigurasi folder upload (src/uploads)
UPLOAD_ROOT = os.path.join(BASE_DIR, 'uploads')
UPLOAD_FOLDER = os.path.join(UPLOAD_ROOT, 'proposal')
UPLOAD_LOGBOOK = os.path.join(UPLOAD_ROOT, 'logbook')
UPLOAD_SIDANG = os.path.join(UPLOAD_ROOT, 'sidang')
UPLOAD_PROFIL = os.path.join(UPLOAD_ROOT, 'profil')

for folder in (UPLOAD_FOLDER, UPLOAD_LOGBOOK, UPLOAD_SIDANG, UPLOAD_PROFIL):
    os.makedirs(folder, exist_ok=True)

ALLOWED_PDF_EXTENSIONS = {'pdf'}
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg'}

MAX_PROPOSAL_BYTES = 5 * 1024 * 1024   # 5 MB
MAX_PROGRESS_BYTES = 5 * 1024 * 1024   # 5 MB
MAX_SIDANG_BYTES = 10 * 1024 * 1024    # 10 MB
MAX_PROFIL_BYTES = 2 * 1024 * 1024     # 2 MB

MIN_BIMBINGAN_SEMPRO = 4  # Minimal ACC per pembimbing untuk Sempro
MIN_BIMBINGAN_SIDANG = 8  # Minimal ACC per pembimbing untuk Sidang Akhir