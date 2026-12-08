"""
一次性数据库迁移：给 users 表补充微信登录字段（openid / unionid）。
幂等：字段已存在则跳过，可重复执行。

用法（backend 目录下）：
    python -m app.migrate_wechat
"""
import sqlite3

from app.config import settings


def _sqlite_path() -> str:
    dsn = settings.DATABASE_URL
    # sqlite+aiosqlite:///./abyss_contract.db -> ./abyss_contract.db
    prefix = "sqlite+aiosqlite:///"
    if dsn.startswith(prefix):
        return dsn[len(prefix):]
    if dsn.startswith("sqlite:///"):
        return dsn[len("sqlite:///"):]
    return dsn


def _columns(conn: sqlite3.Connection) -> set[str]:
    cur = conn.execute("PRAGMA table_info(users)")
    return {row[1] for row in cur.fetchall()}


def migrate() -> None:
    path = _sqlite_path()
    conn = sqlite3.connect(path)
    try:
        cols = _columns(conn)

        if "openid" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN openid VARCHAR(64)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_openid ON users(openid)")
            print("[migrate] 已添加列 openid")
        else:
            print("[migrate] openid 已存在，跳过")

        if "unionid" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN unionid VARCHAR(64)")
            print("[migrate] 已添加列 unionid")
        else:
            print("[migrate] unionid 已存在，跳过")

        conn.commit()
        print("[migrate] 完成")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
