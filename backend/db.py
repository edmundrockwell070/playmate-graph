"""SQLite persistence layer for user accounts, preferences, and game states."""
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "app.db"

_INIT_LOCK = threading.Lock()
_INITIALIZED_PATHS: set[str] = set()


def get_db_path() -> Path:
    configured = os.environ.get("PLAYMATE_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    return DEFAULT_DB_PATH


def _open_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 8000")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            steam_id TEXT UNIQUE,
            nickname TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            active_slot TEXT NOT NULL DEFAULT 'evening',
            bio TEXT NOT NULL DEFAULT '',
            is_demo INTEGER NOT NULL DEFAULT 0,
            warning_count INTEGER NOT NULL DEFAULT 0,
            last_warning_note TEXT NOT NULL DEFAULT '',
            last_warning_at TEXT,
            banned_until TEXT,
            ban_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_preferences (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            liked_tags_json TEXT NOT NULL DEFAULT '[]',
            budget_usd REAL,
            avoid_aspects_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_game_states (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            appid TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('owned', 'wishlist', 'ignored')),
            playtime_minutes INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'manual',
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, appid)
        );

        CREATE INDEX IF NOT EXISTS idx_user_game_states_user_status
            ON user_game_states(user_id, status);

        CREATE TABLE IF NOT EXISTS community_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tags_json TEXT NOT NULL DEFAULT '[]',
            game_appid TEXT,
            status TEXT NOT NULL DEFAULT 'published',
            featured_until TEXT,
            featured_weight REAL NOT NULL DEFAULT 0,
            featured_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            featured_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_community_posts_created
            ON community_posts(created_at DESC);
        CREATE TABLE IF NOT EXISTS community_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL REFERENCES community_posts(id) ON DELETE CASCADE,
            reporter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reason TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            resolution_note TEXT NOT NULL DEFAULT '',
            resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_community_reports_status_created
            ON community_reports(status, created_at DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_community_reports_pending_unique
            ON community_reports(post_id, reporter_id) WHERE status = 'pending';
        CREATE TABLE IF NOT EXISTS community_likes (
            post_id INTEGER NOT NULL REFERENCES community_posts(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            PRIMARY KEY(post_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS community_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL REFERENCES community_posts(id) ON DELETE CASCADE,
            author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_community_comments_post
            ON community_comments(post_id, created_at);

        CREATE TABLE IF NOT EXISTS friendships (
            user_low INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            user_high INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'accepted', 'declined')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(user_low, user_high),
            CHECK (user_low < user_high)
        );
        CREATE INDEX IF NOT EXISTS idx_friendships_inbox
            ON friendships(user_high, status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_friendships_outbox
            ON friendships(user_low, status, updated_at DESC);

        CREATE TABLE IF NOT EXISTS direct_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            read_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_direct_messages_pair_id
            ON direct_messages(sender_id, recipient_id, id);
        CREATE INDEX IF NOT EXISTS idx_direct_messages_recipient_read
            ON direct_messages(recipient_id, read_at, id DESC);

        CREATE TABLE IF NOT EXISTS direct_message_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL REFERENCES direct_messages(id) ON DELETE CASCADE,
            reporter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reported_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reason TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'resolved', 'dismissed')),
            resolution_note TEXT NOT NULL DEFAULT '',
            resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_direct_message_reports_status_created
            ON direct_message_reports(status, created_at DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_direct_message_reports_pending_unique
            ON direct_message_reports(message_id, reporter_id) WHERE status = 'pending';

        CREATE TABLE IF NOT EXISTS user_moderation_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            admin_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            action TEXT NOT NULL CHECK (action IN ('warning', 'ban', 'unban')),
            reason TEXT NOT NULL DEFAULT '',
            duration_hours INTEGER,
            expires_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_user_moderation_actions_user_created
            ON user_moderation_actions(user_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS user_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            related_type TEXT,
            related_id INTEGER,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            read_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_user_notifications_user_read
            ON user_notifications(user_id, is_read, id DESC);

        CREATE TABLE IF NOT EXISTS app_releases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            apk_url TEXT,
            published_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            published_at TEXT NOT NULL,
            is_current INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_app_releases_current
            ON app_releases(is_current, id DESC);

        CREATE TABLE IF NOT EXISTS ai_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL DEFAULT '新对话',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_ai_sessions_user_updated
            ON ai_sessions(user_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS ai_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            cited_games_json TEXT NOT NULL DEFAULT '[]',
            cited_reviews_json TEXT NOT NULL DEFAULT '[]',
            room_draft_json TEXT,
            tool_traces_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_ai_messages_session_id
            ON ai_messages(session_id, id ASC);

        CREATE TABLE IF NOT EXISTS team_rooms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            max_members INTEGER NOT NULL DEFAULT 4 CHECK (max_members BETWEEN 2 AND 4),
            budget_usd REAL,
            schedule_slot TEXT NOT NULL DEFAULT 'evening',
            target_tags_json TEXT NOT NULL DEFAULT '[]',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'recruiting'
                CHECK (status IN ('recruiting', 'voting', 'locked', 'closed')),
            locked_appid TEXT,
            meetup_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_team_rooms_status_updated
            ON team_rooms(status, updated_at DESC);

        CREATE TABLE IF NOT EXISTS team_room_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL REFERENCES team_rooms(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'member')),
            joined_at TEXT NOT NULL,
            UNIQUE(room_id, user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_team_room_members_user
            ON team_room_members(user_id);

        CREATE TABLE IF NOT EXISTS room_candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL REFERENCES team_rooms(id) ON DELETE CASCADE,
            appid TEXT NOT NULL,
            added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(room_id, appid)
        );

        CREATE TABLE IF NOT EXISTS room_votes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL REFERENCES team_rooms(id) ON DELETE CASCADE,
            appid TEXT NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            score INTEGER NOT NULL CHECK (score IN (-1, 1)),
            updated_at TEXT NOT NULL,
            UNIQUE(room_id, appid, user_id)
        );

        CREATE TABLE IF NOT EXISTS room_lock_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL REFERENCES team_rooms(id) ON DELETE CASCADE,
            appid TEXT NOT NULL,
            proposer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_room_lock_proposals_room_status
            ON room_lock_proposals(room_id, status, id DESC);

        CREATE TABLE IF NOT EXISTS room_lock_responses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposal_id INTEGER NOT NULL REFERENCES room_lock_proposals(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            agree INTEGER NOT NULL CHECK (agree IN (0, 1)),
            responded_at TEXT NOT NULL,
            UNIQUE(proposal_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS room_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL REFERENCES team_rooms(id) ON DELETE CASCADE,
            sender_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            msg_type TEXT NOT NULL DEFAULT 'text'
                CHECK (msg_type IN ('text', 'system', 'ai_proposal')),
            content TEXT NOT NULL,
            metadata_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_room_messages_room_id
            ON room_messages(room_id, id ASC);

        CREATE TABLE IF NOT EXISTS room_invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL REFERENCES team_rooms(id) ON DELETE CASCADE,
            inviter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            invitee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled')),
            message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            responded_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_room_invites_invitee_status
            ON room_invites(invitee_id, status, id DESC);

        CREATE INDEX IF NOT EXISTS idx_room_invites_room
            ON room_invites(room_id, invitee_id, status);

        CREATE TABLE IF NOT EXISTS llm_usage_daily (
            usage_date TEXT NOT NULL,
            scope TEXT NOT NULL,
            calls_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (usage_date, scope)
        );
        """
    )
    room_cols = {r["name"] for r in conn.execute("PRAGMA table_info(team_rooms)").fetchall()}
    if "meetup_json" not in room_cols:
        conn.execute("ALTER TABLE team_rooms ADD COLUMN meetup_json TEXT")

    post_cols = {r["name"] for r in conn.execute("PRAGMA table_info(community_posts)").fetchall()}
    post_migrations = {
        "status": "TEXT NOT NULL DEFAULT 'published'",
        "featured_until": "TEXT",
        "featured_weight": "REAL NOT NULL DEFAULT 0",
        "featured_by": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "featured_at": "TEXT",
    }
    for column, definition in post_migrations.items():
        if column not in post_cols:
            conn.execute(f"ALTER TABLE community_posts ADD COLUMN {column} {definition}")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_community_posts_status_created "
        "ON community_posts(status, created_at DESC)"
    )

    user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    user_migrations = {
        "warning_count": "INTEGER NOT NULL DEFAULT 0",
        "last_warning_note": "TEXT NOT NULL DEFAULT ''",
        "last_warning_at": "TEXT",
        "banned_until": "TEXT",
        "ban_reason": "TEXT NOT NULL DEFAULT ''",
    }
    for column, definition in user_migrations.items():
        if column not in user_cols:
            conn.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")


def ensure_db_ready(seed_demo: bool = True) -> Path:
    db_path = get_db_path()
    key = str(db_path.resolve()) if str(db_path) != ":memory:" else ":memory:"
    if key in _INITIALIZED_PATHS:
        return db_path
    with _INIT_LOCK:
        if key in _INITIALIZED_PATHS:
            return db_path
        conn = _open_connection(db_path)
        try:
            _create_schema(conn)
            conn.commit()
            if seed_demo and os.environ.get("PLAYMATE_SKIP_DEMO_SEED", "") != "1":
                from seed_demo import seed_demo_users

                seed_demo_users(conn)
                conn.commit()
            _INITIALIZED_PATHS.add(key)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return db_path


def reset_db_cache() -> None:
    """Allow tests using a fresh PLAYMATE_DB_PATH to re-run initialization cleanly."""
    with _INIT_LOCK:
        _INITIALIZED_PATHS.clear()


@contextmanager
def get_conn():
    db_path = ensure_db_ready()
    conn = _open_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
