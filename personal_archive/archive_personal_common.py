import os
import sys
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
parent_dir = Path(__file__).resolve().parent.parent
sys.path.append(str(parent_dir))
from archive_common import make_hash, check_password, log

BASE_DIR = Path(__file__).resolve().parent
PASSWORD_FILE = BASE_DIR / "password.hash"