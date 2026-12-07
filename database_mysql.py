"""MySQL Database Implementation with Connection Pooling - ExaBot-verify"""
import logging
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pymysql
from dotenv import load_dotenv
from pymysql.cursors import DictCursor

from config import CHECKIN_REWARD, INVITE_REWARD, REGISTER_REWARD

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)


class _ConnectionPool:
    """Thread-safe MySQL connection pool with automatic reconnection."""

    def __init__(self, config: dict, max_size: int = 10):
        self.config = config
        self.max_size = max_size
        self._pool: list = []
        self._lock = threading.Lock()
        self._created = 0

    def get(self) -> pymysql.connections.Connection:
        """Get a connection from the pool, creating one if needed."""
        with self._lock:
            # Try to reuse an existing connection
            while self._pool:
                conn = self._pool.pop()
                try:
                    conn.ping(reconnect=True)
                    return conn
                except Exception:
                    # Connection dead, discard and try next
                    self._created -= 1
                    continue

            # Create a new connection if under limit
            if self._created < self.max_size:
                conn = pymysql.connect(**self.config)
                self._created += 1
                return conn

            # Pool exhausted: create a temporary connection
            logger.warning("Connection pool exhausted, creating temporary connection")
            return pymysql.connect(**self.config)

    def release(self, conn: Optional[pymysql.connections.Connection]) -> None:
        """Return a connection to the pool."""
        if conn is None:
            return
        try:
            conn.ping(reconnect=True)
            with self._lock:
                if len(self._pool) < self.max_size:
                    self._pool.append(conn)
                else:
                    conn.close()
                    self._created -= 1
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            with self._lock:
                self._created -= 1

    def close_all(self) -> None:
        """Close all pooled connections."""
        with self._lock:
            for conn in self._pool:
                try:
                    conn.close()
                except Exception:
                    pass
            self._pool.clear()
            self._created = 0

    @contextmanager
    def connection(self):
        """Context manager for getting and releasing a connection."""
        conn = self.get()
        try:
            yield conn
        finally:
            self.release(conn)


class MySQLDatabase:
    """MySQL database manager with connection pooling."""

    def __init__(self, pool_max_size: int = 10):
        """Initialize database connection settings and schema."""
        self.config = {
            "host": os.getenv("MYSQL_HOST", "localhost"),
            "port": int(os.getenv("MYSQL_PORT", 3306)),
            "user": os.getenv("MYSQL_USER", "exabot_user"),
            "password": os.getenv("MYSQL_PASSWORD", ""),
            "database": os.getenv("MYSQL_DATABASE", "exabot_verify"),
            "charset": "utf8mb4",
            "autocommit": False,
            "connect_timeout": 10,
            "read_timeout": 30,
            "write_timeout": 30,
        }
        self.pool = _ConnectionPool(self.config, max_size=pool_max_size)
        logger.info(
            "MySQL database initialized: %s@%s/%s (pool=%s)",
            self.config["user"],
            self.config["host"],
            self.config["database"],
            pool_max_size,
        )
        self.init_database()

    def _get_conn(self):
        """Get a connection from the pool."""
        return self.pool.get()

    def _release_conn(self, conn) -> None:
        """Release a connection back to the pool."""
        self.pool.release(conn)

    def close_pool(self) -> None:
        """Close all connections in the pool (call on shutdown)."""
        self.pool.close_all()

    @contextmanager
    def _managed_cursor(self, dict_cursor: bool = False):
        """Context manager for database operations with automatic connection handling."""
        conn = self._get_conn()
        cursor_class = DictCursor if dict_cursor else None
        cursor = conn.cursor(cursor_class)
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            self._release_conn(conn)

    def init_database(self):
        """Create required database tables if they do not exist."""
        with self._managed_cursor() as cursor:
            # Users table
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY,
                    username VARCHAR(255),
                    full_name VARCHAR(255),
                    balance INT DEFAULT 1,
                    is_blocked TINYINT(1) DEFAULT 0,
                    invited_by BIGINT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    last_checkin DATETIME NULL,
                    INDEX idx_username (username),
                    INDEX idx_invited_by (invited_by)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

            # Invitations table
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS invitations (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    inviter_id BIGINT NOT NULL,
                    invitee_id BIGINT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_inviter (inviter_id),
                    INDEX idx_invitee (invitee_id),
                    FOREIGN KEY (inviter_id) REFERENCES users(user_id),
                    FOREIGN KEY (invitee_id) REFERENCES users(user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

            # Verifications table
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS verifications (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    verification_type VARCHAR(50) NOT NULL,
                    verification_url TEXT,
                    verification_id VARCHAR(255),
                    status VARCHAR(50) NOT NULL,
                    result TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_user_id (user_id),
                    INDEX idx_type (verification_type),
                    INDEX idx_created (created_at),
                    FOREIGN KEY (user_id) REFERENCES users(user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

            # Redeem keys table
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS card_keys (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    key_code VARCHAR(100) UNIQUE NOT NULL,
                    balance INT NOT NULL,
                    max_uses INT DEFAULT 1,
                    current_uses INT DEFAULT 0,
                    expire_at DATETIME NULL,
                    created_by BIGINT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_key_code (key_code),
                    INDEX idx_created_by (created_by)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

            # Redeem key usage log
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS card_key_usage (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    key_code VARCHAR(100) NOT NULL,
                    user_id BIGINT NOT NULL,
                    used_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_key_user (key_code, user_id),
                    INDEX idx_key_code (key_code),
                    INDEX idx_user_id (user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

            # Runtime settings table (e.g. per-platform program IDs)
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    setting_key VARCHAR(100) PRIMARY KEY,
                    setting_value TEXT,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )

        logger.info("MySQL database tables initialized")

    def create_user(
        self, user_id: int, username: str, full_name: str, invited_by: Optional[int] = None
    ) -> bool:
        """Create a new user and award referral bonus if applicable."""
        # Prevent self-referral credit farming
        if invited_by is not None and invited_by == user_id:
            invited_by = None

        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO users (user_id, username, full_name, balance, invited_by, created_at)
                    VALUES (%s, %s, %s, %s, %s, NOW())
                    """,
                    (user_id, username, full_name, REGISTER_REWARD, invited_by),
                )

                if invited_by:
                    cursor.execute(
                        "UPDATE users SET balance = balance + %s WHERE user_id = %s",
                        (INVITE_REWARD, invited_by),
                    )

                    cursor.execute(
                        """
                        INSERT INTO invitations (inviter_id, invitee_id, created_at)
                        VALUES (%s, %s, NOW())
                        """,
                        (invited_by, user_id),
                    )

            return True

        except pymysql.err.IntegrityError:
            return False
        except Exception as e:
            logger.error("Failed to create user: %s", e)
            return False

    def update_user_profile(self, user_id: int, username: str, full_name: str) -> bool:
        """Update a user's cached profile information."""
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    "UPDATE users SET username = %s, full_name = %s WHERE user_id = %s",
                    (username, full_name, user_id),
                )
            return True
        except Exception as e:
            logger.error("Failed to update user profile: %s", e)
            return False

    def get_setting(self, key: str) -> Optional[str]:
        """Return a runtime setting value (or None when it is not set)."""
        if not key:
            return None
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                cursor.execute(
                    "SELECT setting_value FROM settings WHERE setting_key = %s",
                    (key,),
                )
                row = cursor.fetchone()
                if not row:
                    return None
                value = row.get("setting_value") if isinstance(row, dict) else row[0]
                return value
        except Exception as e:
            logger.error("Failed to read setting '%s': %s", key, e)
            return None

    def set_setting(self, key: str, value: str) -> bool:
        """Create or update a runtime setting."""
        if not key:
            return False
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO settings (setting_key, setting_value, updated_at)
                    VALUES (%s, %s, NOW())
                    ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value), updated_at = NOW()
                    """,
                    (key, value),
                )
            return True
        except Exception as e:
            logger.error("Failed to store setting '%s': %s", key, e)
            return False

    def delete_setting(self, key: str) -> bool:
        """Delete a runtime setting."""
        if not key:
            return False
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    "DELETE FROM settings WHERE setting_key = %s",
                    (key,),
                )
            return True
        except Exception as e:
            logger.error("Failed to delete setting '%s': %s", key, e)
            return False

    def get_settings(self) -> Dict[str, str]:
        """Return all runtime settings as a key/value mapping."""
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                cursor.execute("SELECT setting_key, setting_value FROM settings")
                rows = cursor.fetchall() or []
            return {
                row["setting_key"]: row["setting_value"]
                for row in rows
                if isinstance(row, dict)
            }
        except Exception as e:
            logger.error("Failed to read settings: %s", e)
            return {}

    def get_user(self, user_id: int) -> Optional[Dict]:
        """Fetch user record by user_id."""
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                cursor.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
                row = cursor.fetchone()

                if row:
                    result = dict(row)
                    if result.get("created_at"):
                        result["created_at"] = result["created_at"].isoformat()
                    if result.get("last_checkin"):
                        result["last_checkin"] = result["last_checkin"].isoformat()
                    return result
                return None

        except Exception as e:
            logger.error("Failed to get user: %s", e)
            return None

    def user_exists(self, user_id: int) -> bool:
        """Return True if the user exists."""
        return self.get_user(user_id) is not None

    def is_user_blocked(self, user_id: int) -> bool:
        """Return True if the user is blocked."""
        user = self.get_user(user_id)
        return bool(user and user.get("is_blocked") == 1)

    def block_user(self, user_id: int) -> bool:
        """Block a user."""
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    "UPDATE users SET is_blocked = 1 WHERE user_id = %s", (user_id,)
                )
            return True
        except Exception as e:
            logger.error("Failed to block user: %s", e)
            return False

    def unblock_user(self, user_id: int) -> bool:
        """Unblock a user."""
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    "UPDATE users SET is_blocked = 0 WHERE user_id = %s", (user_id,)
                )
            return True
        except Exception as e:
            logger.error("Failed to unblock user: %s", e)
            return False

    def get_blacklist(self) -> List[Dict]:
        """Return all blocked users."""
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                cursor.execute("SELECT * FROM users WHERE is_blocked = 1")
                return list(cursor.fetchall())
        except Exception as e:
            logger.error("Failed to get blacklist: %s", e)
            return []

    def add_balance(self, user_id: int, amount: int) -> bool:
        """Add credits to a user's balance."""
        if amount <= 0:
            return False
        if not self.user_exists(user_id):
            return False

        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    "UPDATE users SET balance = balance + %s WHERE user_id = %s",
                    (amount, user_id),
                )
            return True
        except Exception as e:
            logger.error("Failed to add balance: %s", e)
            return False

    def deduct_balance(self, user_id: int, amount: int) -> bool:
        """Atomically deduct credits from a user's balance."""
        if amount <= 0:
            return False
        if not self.user_exists(user_id):
            return False

        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE users
                    SET balance = balance - %s
                    WHERE user_id = %s AND balance >= %s
                    """,
                    (amount, user_id, amount),
                )
                # rowcount == 0 means the balance was insufficient
                return cursor.rowcount > 0
        except Exception as e:
            logger.error("Failed to deduct balance: %s", e)
            return False

    def can_checkin(self, user_id: int) -> bool:
        """Return True if the user has not checked in today."""
        user = self.get_user(user_id)
        if not user:
            return False

        last_checkin = user.get("last_checkin")
        if not last_checkin:
            return True

        try:
            last_date = datetime.fromisoformat(last_checkin).date()
            today = datetime.now().date()
            return last_date < today
        except Exception as e:
            logger.error("Failed to parse checkin date: %s", e)
            return False

    def checkin(self, user_id: int) -> bool:
        """Atomically perform daily check-in and award credits."""
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE users
                    SET balance = balance + %s, last_checkin = NOW()
                    WHERE user_id = %s
                    AND (
                        last_checkin IS NULL
                        OR DATE(last_checkin) < CURDATE()
                    )
                    """,
                    (CHECKIN_REWARD, user_id),
                )
                # rowcount == 0 means the user already checked in today
                return cursor.rowcount > 0
        except Exception as e:
            logger.error("Check-in failed: %s", e)
            return False

    def add_verification(
        self,
        user_id: int,
        verification_type: str,
        verification_url: str,
        status: str,
        result: str = "",
        verification_id: str = "",
    ) -> bool:
        """Record a verification attempt."""
        try:
            with self._managed_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO verifications
                    (user_id, verification_type, verification_url, verification_id, status, result, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    """,
                    (
                        user_id,
                        verification_type,
                        verification_url,
                        verification_id,
                        status,
                        result,
                    ),
                )
            return True
        except Exception as e:
            logger.error("Failed to add verification record: %s", e)
            return False

    def get_user_verifications(self, user_id: int) -> List[Dict]:
        """Return verification history for a user."""
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM verifications
                    WHERE user_id = %s
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                )
                return list(cursor.fetchall())
        except Exception as e:
            logger.error("Failed to get user verifications: %s", e)
            return []

    def create_card_key(
        self,
        key_code: str,
        balance: int,
        created_by: int,
        max_uses: int = 1,
        expire_days: Optional[int] = None,
    ) -> bool:
        """Create a new redeem key."""
        try:
            expire_at = None
            if expire_days:
                expire_at = datetime.now() + timedelta(days=expire_days)

            with self._managed_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO card_keys (key_code, balance, max_uses, created_by, created_at, expire_at)
                    VALUES (%s, %s, %s, %s, NOW(), %s)
                    """,
                    (key_code, balance, max_uses, created_by, expire_at),
                )
            return True

        except pymysql.err.IntegrityError:
            logger.error("Redeem key already exists: %s", key_code)
            return False
        except Exception as e:
            logger.error("Failed to create redeem key: %s", e)
            return False

    def use_card_key(self, key_code: str, user_id: int) -> Optional[int]:
        """Redeem a key atomically and return awarded credits or an error code."""
        try:
            conn = self._get_conn()
            cursor = conn.cursor(DictCursor)

            try:
                cursor.execute(
                    "SELECT * FROM card_keys WHERE key_code = %s FOR UPDATE",
                    (key_code,),
                )
                card = cursor.fetchone()

                if not card:
                    conn.rollback()
                    return None

                if card["expire_at"] and datetime.now() > card["expire_at"]:
                    conn.rollback()
                    return -2

                if card["current_uses"] >= card["max_uses"]:
                    conn.rollback()
                    return -1

                cursor.execute(
                    "SELECT COUNT(*) as count FROM card_key_usage WHERE key_code = %s AND user_id = %s",
                    (key_code, user_id),
                )
                count = cursor.fetchone()
                if count["count"] > 0:
                    conn.rollback()
                    return -3

                cursor.execute(
                    """
                    UPDATE card_keys
                    SET current_uses = current_uses + 1
                    WHERE key_code = %s AND current_uses < max_uses
                    """,
                    (key_code,),
                )
                if cursor.rowcount == 0:
                    conn.rollback()
                    return -1

                cursor.execute(
                    "INSERT INTO card_key_usage (key_code, user_id, used_at) VALUES (%s, %s, NOW())",
                    (key_code, user_id),
                )

                cursor.execute(
                    "UPDATE users SET balance = balance + %s WHERE user_id = %s",
                    (card["balance"], user_id),
                )

                conn.commit()
                return card["balance"]

            except pymysql.err.IntegrityError as e:
                conn.rollback()
                if "uk_key_user" in str(e) or "Duplicate" in str(e):
                    return -3
                logger.error("Database integrity error redeeming key: %s", e)
                return None
            except Exception as e:
                conn.rollback()
                logger.error("Failed to redeem key: %s", e)
                return None
            finally:
                cursor.close()
                self._release_conn(conn)

        except Exception as e:
            logger.error("Failed to get connection for key redemption: %s", e)
            return None

    def get_card_key_info(self, key_code: str) -> Optional[Dict]:
        """Return metadata for a redeem key."""
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                cursor.execute("SELECT * FROM card_keys WHERE key_code = %s", (key_code,))
                return cursor.fetchone()
        except Exception as e:
            logger.error("Failed to get card key info: %s", e)
            return None

    def get_all_card_keys(self, created_by: Optional[int] = None) -> List[Dict]:
        """Return all redeem keys, optionally filtered by creator."""
        try:
            with self._managed_cursor(dict_cursor=True) as cursor:
                if created_by:
                    cursor.execute(
                        "SELECT * FROM card_keys WHERE created_by = %s ORDER BY created_at DESC",
                        (created_by,),
                    )
                else:
                    cursor.execute("SELECT * FROM card_keys ORDER BY created_at DESC")

                return list(cursor.fetchall())
        except Exception as e:
            logger.error("Failed to get card keys: %s", e)
            return []

    def get_all_user_ids(self) -> List[int]:
        """Return all registered user IDs."""
        try:
            with self._managed_cursor() as cursor:
                cursor.execute("SELECT user_id FROM users")
                rows = cursor.fetchall()
                return [row[0] for row in rows]
        except Exception as e:
            logger.error("Failed to get user IDs: %s", e)
            return []


# Alias kept for compatibility
Database = MySQLDatabase
