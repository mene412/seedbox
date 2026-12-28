import os, sqlite3, time
from pathlib import Path
from datetime import datetime

db_path = Path(os.getenv("DATABASE_PATH", "/data/seedbox.sqlite3"))
backup_dir = Path(os.getenv("BACKUP_DIR", "/data/backups"))
backup_dir.mkdir(parents=True, exist_ok=True)

while True:
    if db_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = backup_dir / f"seedbox-{stamp}.sqlite3"
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        # Keep the 30 most recent daily backups.
        backups = sorted(
            (*backup_dir.glob("seedbox-*.sqlite3"), *backup_dir.glob("mybooks-*.sqlite3")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in backups[30:]:
            old.unlink(missing_ok=True)
    time.sleep(86400)
