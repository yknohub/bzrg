import os, sqlite3, subprocess
from datetime import datetime, timezone
from pathlib import Path

VAULT_DIR = Path("/srv/bzrg/teams/atsh/swp/vault")
KEY_FILE = VAULT_DIR / ".master_key"
DB_FILE = VAULT_DIR / "secrets.db"

def _key_hex() -> str:
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    if not KEY_FILE.exists():
        KEY_FILE.write_bytes(os.urandom(32))
        KEY_FILE.chmod(0o600)
    return KEY_FILE.read_bytes().hex()

def _db():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, category TEXT, cipher_b64 TEXT, updated_at TEXT)")
    return conn

def set_secret(name: str, category: str, value: str):
    cipher = subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-base64", "-A", "-pass", f"pass:{_key_hex()}"],
        input=value.encode("utf-8"), capture_output=True, check=True
    ).stdout.decode().strip()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO secrets (name, category, cipher_b64, updated_at) VALUES (?, ?, ?, ?)", (name, category, cipher, datetime.now(timezone.utc).isoformat()))
    conn.commit()
    conn.close()

def get_secret(name: str) -> str:
    conn = _db()
    row = conn.execute("SELECT cipher_b64 FROM secrets WHERE name=?", (name,)).fetchone()
    conn.close()
    if not row:
        return ""
    return subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-base64", "-A", "-pass", f"pass:{_key_hex()}"],
        input=row[0].encode("utf-8"), capture_output=True, check=True
    ).stdout.decode()

def list_keys() -> list:
    conn = _db()
    rows = conn.execute("SELECT name, category FROM secrets ORDER BY category, name").fetchall()
    conn.close()
    return rows
