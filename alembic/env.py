import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool
from alembic import context

# ------------------------------------------------------------------------
# 1. SETUP PATH SYSTEM
# Tambahkan folder root project ke path python agar bisa import folder 'app'
# ------------------------------------------------------------------------
sys.path.append(os.getcwd())

# ------------------------------------------------------------------------
# 2. IMPORT CONFIG & MODELS APP
# ------------------------------------------------------------------------
from app.core.config import settings  # Mengambil URL DB dari .env
from app.models.base import Base      # Mengambil Metadata SQLAlchemy

# Import semua model agar terdeteksi oleh Alembic saat autogenerate
# (Pastikan file app/models/__init__.py Anda sudah meng-import User & Transaction)
from app.models import * # ------------------------------------------------------------------------
# 3. KONFIGURASI ALEMBIC
# ------------------------------------------------------------------------
# ini adalah objek Config Alembic, yang menyediakan akses ke nilai-nilai
# dalam file .ini yang sedang digunakan.
config = context.config

# Interpretasikan file konfigurasi untuk logging Python.
# Baris ini pada dasarnya mensetup logger.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ------------------------------------------------------------------------
# 4. OVERRIDE URL DATABASE
# Penting: Kita timpa URL di alembic.ini dengan URL dari settings (env vars)
# ------------------------------------------------------------------------
config.set_main_option("sqlalchemy.url", settings.SQLALCHEMY_DATABASE_URI)

# Set target metadata agar autogenerate berfungsi
target_metadata = Base.metadata

# ------------------------------------------------------------------------
# 5. FUNGSI MIGRASI (OFFLINE & ONLINE)
# ------------------------------------------------------------------------

def run_migrations_offline() -> None:
    """Jalankan migrasi dalam mode 'offline'.

    Ini mengkonfigurasi context hanya dengan URL dan bukan Engine.
    Pemanggilan ke context.execute() akan memancarkan string string ke
    output script.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Jalankan migrasi dalam mode 'online'.

    Dalam skenario ini kita perlu membuat Engine dan menghubungkan
    koneksi dengan context.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()