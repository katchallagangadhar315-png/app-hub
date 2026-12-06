"""user_only_personal_hub

Revision ID: 8f3a1c2d4e50
Revises: 32bf1fb7e035
Create Date: 2026-11-29 11:20:00.000000
"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


revision: str = "8f3a1c2d4e50"
down_revision: Union[str, None] = "32bf1fb7e035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    is_offline = context.is_offline_mode()

    users_rows = []
    first_user_id = None
    user_by_email = {}
    user_by_name = {}
    legacy_cats = []
    legacy_cat_map = {}
    legacy_apps = []
    legacy_favs = set()
    legacy_launches = []
    creator_by_app: dict[int, int] = {}
    legacy_audit_rows = []

    if not is_offline:
        # Read legacy data before transforming tables
        users_rows = conn.execute(sa.text("SELECT id, email, full_name FROM users ORDER BY id ASC")).fetchall()
        first_user_id = users_rows[0][0] if users_rows else None
        user_by_email = {str(r[1]).lower(): r[0] for r in users_rows}
        user_by_name = {str(r[2]).lower(): r[0] for r in users_rows}

        legacy_cats = conn.execute(
            sa.text("SELECT id, name, color, sort_order, created_at FROM categories ORDER BY sort_order ASC, id ASC")
        ).fetchall()
        legacy_cat_map = {r[0]: r for r in legacy_cats}

        legacy_apps = conn.execute(
            sa.text(
                "SELECT id, name, url, description, icon_value, category_id, tags, owner, open_mode, "
                "health_check_enabled, last_health_status, last_response_time_ms, last_checked_at, "
                "created_at, updated_at, deleted_at FROM apps ORDER BY id ASC"
            )
        ).fetchall()

        legacy_favs = set(
            (r[0], r[1]) for r in conn.execute(sa.text("SELECT user_id, app_id FROM favorites")).fetchall()
        )

        legacy_launches = conn.execute(
            sa.text("SELECT id, user_id, app_id, launched_at FROM launch_logs ORDER BY id ASC")
        ).fetchall()

        for uid, tid in conn.execute(
            sa.text(
                "SELECT user_id, target_id FROM audit_logs "
                "WHERE action = 'app.create' AND target_type = 'app' AND user_id IS NOT NULL"
            )
        ).fetchall():
            try:
                creator_by_app[int(tid)] = int(uid)
            except (TypeError, ValueError):
                pass

        legacy_audit_rows = conn.execute(
            sa.text("SELECT id, user_id, action, source, details, created_at FROM audit_logs ORDER BY id ASC")
        ).fetchall()

    # 1. Drop obsolete tables (drop apps before categories to satisfy PostgreSQL FK constraints)
    for tbl in (
        "access_requests",
        "app_groups",
        "user_groups",
        "app_user_grants",
        "groups",
        "site_settings",
        "app_health_logs",
        "favorites",
        "launch_logs",
        "apps",
    ):
        op.drop_table(tbl)

    # 2. Transform users table (remove role & is_active, rename fields, add per-user AI settings)
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.alter_column("full_name", new_column_name="name")
        batch_op.alter_column("hashed_password", new_column_name="password_hash")
        batch_op.alter_column("theme_preference", new_column_name="theme")
        batch_op.alter_column("default_view", new_column_name="view_mode")
        batch_op.drop_column("role")
        batch_op.drop_column("is_active")
        batch_op.add_column(
            sa.Column("ai_confirm_all", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.add_column(
            sa.Column("ai_tokens_used_month", sa.Integer(), server_default=sa.text("0"), nullable=False)
        )
        batch_op.add_column(
            sa.Column("ai_token_usage_month", sa.String(length=7), server_default="", nullable=False)
        )

    # 3. Rebuild categories as per-user
    op.drop_table("categories")
    op.create_table(
        "categories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("color", sa.String(length=20), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "name", name="uq_category_user_name"),
    )
    op.create_index(op.f("ix_categories_id"), "categories", ["id"], unique=False)
    op.create_index(op.f("ix_categories_user_id"), "categories", ["user_id"], unique=False)

    # 4. Create user_apps table
    op.create_table(
        "user_apps",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("icon", sa.String(length=255), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("tags", sa.String(length=500), nullable=False),
        sa.Column("open_mode", sa.String(length=20), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("is_favorite", sa.Boolean(), nullable=False),
        sa.Column("launch_count", sa.Integer(), nullable=False),
        sa.Column("last_launched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("health_check_enabled", sa.Boolean(), nullable=False),
        sa.Column("last_health_status", sa.String(length=20), nullable=False),
        sa.Column("last_response_time_ms", sa.Integer(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_apps_category_id"), "user_apps", ["category_id"], unique=False)
    op.create_index(op.f("ix_user_apps_deleted_at"), "user_apps", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_user_apps_id"), "user_apps", ["id"], unique=False)
    op.create_index(op.f("ix_user_apps_user_id"), "user_apps", ["user_id"], unique=False)
    op.create_index(
        "uq_user_app_lower_url",
        "user_apps",
        ["user_id", sa.text("lower(url)")],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 5. Migrate legacy categories and apps into user-owned rows
    new_cat_id_by_owner_and_old: dict[tuple[int, int], int] = {}
    if first_user_id is not None:
        # Pre-seed legacy categories for first_user_id
        for old_cid, cname, ccolor, cpos, ccreated in legacy_cats:
            conn.execute(
                sa.text(
                    "INSERT INTO categories (user_id, name, color, position, created_at) "
                    "VALUES (:uid, :name, :color, :pos, :created)"
                ),
                {"uid": first_user_id, "name": cname, "color": ccolor, "pos": cpos, "created": ccreated},
            )
            new_id = conn.execute(
                sa.text("SELECT id FROM categories WHERE user_id = :uid AND name = :name"),
                {"uid": first_user_id, "name": cname},
            ).scalar()
            new_cat_id_by_owner_and_old[(first_user_id, old_cid)] = new_id

    launch_stats_by_app: dict[int, tuple[int, object]] = {}
    for _lid, _luid, laid, lts in legacy_launches:
        cnt, last_ts = launch_stats_by_app.get(laid, (0, None))
        launch_stats_by_app[laid] = (cnt + 1, lts)

    migrated_app_ids: set[int] = set()
    seen_user_urls: set[tuple[int, str]] = set()
    if first_user_id is not None:
        for pos, app_row in enumerate(legacy_apps, start=1):
            (
                aid,
                aname,
                aurl,
                adesc,
                aicon,
                acat_id,
                atags,
                aowner,
                aopen_mode,
                ahc_en,
                ahc_st,
                ahc_ms,
                ahc_at,
                acreated,
                aupdated,
                adel,
            ) = app_row

            owner_id = creator_by_app.get(aid)
            if not owner_id and aowner:
                owner_key = str(aowner).strip().lower()
                owner_id = user_by_email.get(owner_key) or user_by_name.get(owner_key)
            if not owner_id:
                owner_id = first_user_id

            url_key = (owner_id, str(aurl).strip().lower())
            if adel is None and url_key in seen_user_urls:
                continue
            if adel is None:
                seen_user_urls.add(url_key)

            resolved_cat_id = None
            if acat_id and acat_id in legacy_cat_map:
                if (owner_id, acat_id) not in new_cat_id_by_owner_and_old:
                    _ocid, cname, ccolor, cpos, ccreated = legacy_cat_map[acat_id]
                    conn.execute(
                        sa.text(
                            "INSERT INTO categories (user_id, name, color, position, created_at) "
                            "VALUES (:uid, :name, :color, :pos, :created)"
                        ),
                        {"uid": owner_id, "name": cname, "color": ccolor, "pos": cpos, "created": ccreated},
                    )
                    new_id = conn.execute(
                        sa.text("SELECT id FROM categories WHERE user_id = :uid AND name = :name"),
                        {"uid": owner_id, "name": cname},
                    ).scalar()
                    new_cat_id_by_owner_and_old[(owner_id, acat_id)] = new_id
                resolved_cat_id = new_cat_id_by_owner_and_old[(owner_id, acat_id)]

            l_cnt, l_last = launch_stats_by_app.get(aid, (0, None))
            icon_val = aicon or str(aname)[:2].upper()

            conn.execute(
                sa.text(
                    "INSERT INTO user_apps "
                    "(id, user_id, name, url, description, icon, category_id, tags, open_mode, position, "
                    "is_favorite, launch_count, last_launched_at, health_check_enabled, last_health_status, "
                    "last_response_time_ms, last_checked_at, deleted_at, created_at, updated_at) "
                    "VALUES (:id, :uid, :name, :url, :desc, :icon, :cat_id, :tags, :open_mode, :pos, "
                    ":fav, :lcnt, :llast, :hcen, :hcst, :hcms, :hcat, :del, :created, :updated)"
                ),
                {
                    "id": aid,
                    "uid": owner_id,
                    "name": aname,
                    "url": aurl,
                    "desc": adesc,
                    "icon": icon_val,
                    "cat_id": resolved_cat_id,
                    "tags": atags,
                    "open_mode": aopen_mode,
                    "pos": pos,
                    "fav": (owner_id, aid) in legacy_favs,
                    "lcnt": l_cnt,
                    "llast": l_last,
                    "hcen": bool(ahc_en),
                    "hcst": ahc_st,
                    "hcms": ahc_ms,
                    "hcat": ahc_at,
                    "del": adel,
                    "created": acreated,
                    "updated": aupdated,
                },
            )
            migrated_app_ids.add(aid)

    # 6. Recreate launch_logs pointing to user_apps
    op.create_table(
        "launch_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("user_app_id", sa.Integer(), nullable=False),
        sa.Column("launched_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_app_id"], ["user_apps.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_launch_logs_id"), "launch_logs", ["id"], unique=False)
    op.create_index(op.f("ix_launch_logs_launched_at"), "launch_logs", ["launched_at"], unique=False)
    op.create_index(op.f("ix_launch_logs_user_app_id"), "launch_logs", ["user_app_id"], unique=False)
    op.create_index(op.f("ix_launch_logs_user_id"), "launch_logs", ["user_id"], unique=False)

    valid_user_ids = {r[0] for r in users_rows}
    for lid, luid, laid, lts in legacy_launches:
        if laid in migrated_app_ids and luid in valid_user_ids:
            conn.execute(
                sa.text("INSERT INTO launch_logs (id, user_id, user_app_id, launched_at) VALUES (:id, :uid, :aid, :ts)"),
                {"id": lid, "uid": luid, "aid": laid, "ts": lts},
            )

    # 7. (Legacy apps table already dropped in step 1 before categories)

    # 8. Update assistant_actions columns & status values
    with op.batch_alter_table("assistant_actions", schema=None) as batch_op:
        batch_op.alter_column("action_type", new_column_name="type")
        batch_op.alter_column("previous_state_json", new_column_name="before_state_json")
        batch_op.drop_column("target_app_id")
        batch_op.drop_column("target_category_id")
        batch_op.drop_column("confirmed_at")
    conn.execute(sa.text("UPDATE assistant_actions SET status = 'applied' WHERE status = 'confirmed'"))

    # 9. Rebuild audit_logs with strict user_id + source ('ui'|'ai') + details_json
    op.drop_table("audit_logs")
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"], unique=False)
    op.create_index(op.f("ix_audit_logs_created_at"), "audit_logs", ["created_at"], unique=False)
    op.create_index(op.f("ix_audit_logs_id"), "audit_logs", ["id"], unique=False)
    op.create_index(op.f("ix_audit_logs_source"), "audit_logs", ["source"], unique=False)
    op.create_index(op.f("ix_audit_logs_user_id"), "audit_logs", ["user_id"], unique=False)

    if first_user_id is not None:
        for au_id, au_uid, au_act, au_src, au_det, au_ts in legacy_audit_rows:
            target_uid = au_uid if au_uid in valid_user_ids else first_user_id
            norm_src = "ai" if au_src == "ai_assistant" else "ui"
            conn.execute(
                sa.text(
                    "INSERT INTO audit_logs (id, user_id, action, source, details_json, created_at) "
                    "VALUES (:id, :uid, :act, :src, :det, :ts)"
                ),
                {
                    "id": au_id,
                    "uid": target_uid,
                    "act": au_act,
                    "src": norm_src,
                    "det": au_det or "{}",
                    "ts": au_ts,
                },
            )

    if not is_offline and conn.dialect.name == "postgresql":
        for seq_table in ("user_apps", "launch_logs", "audit_logs", "categories"):
            conn.execute(
                sa.text(
                    f"SELECT setval(pg_get_serial_sequence('{seq_table}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {seq_table}), 1), "
                    f"(SELECT COUNT(*) > 0 FROM {seq_table}))"
                )
            )


def downgrade() -> None:
    # Restore prior schema structure (for empty/dev rollbacks)
    with op.batch_alter_table("assistant_actions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("target_category_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("target_app_id", sa.Integer(), nullable=True))
        batch_op.alter_column("before_state_json", new_column_name="previous_state_json")
        batch_op.alter_column("type", new_column_name="action_type")

    op.drop_table("launch_logs")
    op.drop_table("user_apps")
    op.drop_table("categories")
    op.drop_table("audit_logs")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("ai_token_usage_month")
        batch_op.drop_column("ai_tokens_used_month")
        batch_op.drop_column("ai_confirm_all")
        batch_op.add_column(sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False))
        batch_op.add_column(sa.Column("role", sa.String(length=20), server_default="user", nullable=False))
        batch_op.alter_column("view_mode", new_column_name="default_view")
        batch_op.alter_column("theme", new_column_name="theme_preference")
        batch_op.alter_column("password_hash", new_column_name="hashed_password")
        batch_op.alter_column("name", new_column_name="full_name")

    op.create_table(
        "categories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("color", sa.String(length=20), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "apps",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("icon_type", sa.String(length=20), nullable=False),
        sa.Column("icon_value", sa.String(length=255), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("tags", sa.String(length=500), nullable=False),
        sa.Column("owner", sa.String(length=120), nullable=False),
        sa.Column("visibility", sa.String(length=20), nullable=False),
        sa.Column("open_mode", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("health_check_enabled", sa.Boolean(), nullable=False),
        sa.Column("last_health_status", sa.String(length=20), nullable=False),
        sa.Column("last_response_time_ms", sa.Integer(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("actor_email", sa.String(length=255), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("target_type", sa.String(length=50), nullable=False),
        sa.Column("target_id", sa.String(length=50), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "launch_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("launched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "favorites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "user_groups",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "group_id"),
    )
    op.create_table(
        "app_groups",
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("app_id", "group_id"),
    )
    op.create_table(
        "app_user_grants",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "app_health_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("response_time_ms", sa.Integer(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "access_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("app_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "site_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("site_title", sa.String(length=120), nullable=False),
        sa.Column("logo_url", sa.String(length=500), nullable=False),
        sa.Column("accent_color", sa.String(length=20), nullable=False),
        sa.Column("announcement_text", sa.Text(), nullable=False),
        sa.Column("health_check_interval_minutes", sa.Integer(), nullable=False),
        sa.Column("allow_self_registration", sa.Boolean(), nullable=False),
        sa.Column("ai_enabled", sa.Boolean(), nullable=False),
        sa.Column("ai_auto_confirm_non_destructive", sa.Boolean(), nullable=False),
        sa.Column("ai_monthly_token_cap", sa.Integer(), nullable=False),
        sa.Column("ai_tokens_used_month", sa.Integer(), nullable=False),
        sa.Column("ai_token_usage_month", sa.String(length=7), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
