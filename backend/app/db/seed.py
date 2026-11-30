"""Optional demo user seed script (no admin accounts or roles)."""

import logging
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.models import Category, User, UserApp

logger = logging.getLogger("app_hub.seed")

DEFAULT_STARTER_CATEGORIES = [
    ("Coding", "#4f46e5", 1),
    ("Productivity", "#0ea5e9", 2),
    ("Communication", "#10b981", 3),
    ("Learning", "#8b5cf6", 4),
    ("Finance", "#f59e0b", 5),
]


def seed_starter_categories_for_user(db: Session, user_id: int) -> dict[str, Category]:
    """Create starter categories for a newly registered or seeded user if none exist."""
    existing = db.scalars(select(Category).where(Category.user_id == user_id)).all()
    if existing:
        return {c.name: c for c in existing}

    cats: dict[str, Category] = {}
    for name, color, pos in DEFAULT_STARTER_CATEGORIES:
        cat = Category(user_id=user_id, name=name, color=color, position=pos)
        db.add(cat)
        db.flush()
        cats[name] = cat
    return cats


def seed_database(db: Session) -> None:
    """Optionally seed a demo user with starter categories and sample apps when SEED_DEMO_USER=true."""
    if not settings.SEED_DEMO_USER:
        return

    demo_email = settings.DEMO_USER_EMAIL.lower().strip()
    user = db.scalar(select(User).where(User.email == demo_email))
    if not user:
        user = User(
            email=demo_email,
            name=settings.DEMO_USER_NAME,
            password_hash=hash_password(settings.DEMO_USER_PASSWORD),
            avatar="🚀",
            theme="system",
            view_mode="grid",
        )
        db.add(user)
        db.flush()
        logger.info("Seeded optional demo user: %s", demo_email)

    cats = seed_starter_categories_for_user(db, user.id)

    if db.query(UserApp).filter(UserApp.user_id == user.id).count() == 0:
        starter_apps = [
            ("GitHub", "https://github.com", "Code hosting, pull requests, and CI/CD workflows.", "🐙", "Coding", "git,code,devops"),
            ("LeetCode", "https://leetcode.com", "Algorithmic coding interview challenges and contests.", "💻", "Coding", "dsa,coding,practice"),
            ("Notion", "https://www.notion.so", "All-in-one workspace for notes, docs, and projects.", "📝", "Productivity", "notes,wiki,docs"),
            ("Google Drive", "https://drive.google.com", "Cloud storage and collaborative file sharing.", "📁", "Productivity", "storage,files,cloud"),
            ("Excalidraw", "https://excalidraw.com", "Virtual whiteboard for diagrams and system design.", "✏️", "Productivity", "diagrams,whiteboard"),
            ("Slack", "https://slack.com", "Team messaging and channel integrations.", "💬", "Communication", "chat,team"),
            ("YouTube", "https://www.youtube.com", "Tech talks, lectures, and engineering tutorials.", "▶️", "Learning", "video,tutorials"),
            ("Coursera", "https://www.coursera.org", "Online courses and university specializations.", "🎓", "Learning", "courses,mooc"),
        ]
        for idx, (name, url, desc, icon, cat_name, tags) in enumerate(starter_apps, start=1):
            db.add(
                UserApp(
                    user_id=user.id,
                    name=name,
                    url=url,
                    description=desc,
                    icon=icon,
                    category_id=cats[cat_name].id,
                    tags=tags,
                    open_mode="iframe" if name == "Excalidraw" else "new_tab",
                    position=idx,
                    is_favorite=(name in ("GitHub", "Notion")),
                )
            )
        logger.info("Seeded %d starter apps for demo user", len(starter_apps))

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        logger.info("Demo seed already applied by another worker")
