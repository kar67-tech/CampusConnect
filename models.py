from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

db = SQLAlchemy()


class Membership(db.Model):
    __tablename__ = "membership"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    group_id = db.Column(db.Integer, db.ForeignKey("study_group.id"), nullable=False)

    user = db.relationship("User", back_populates="memberships")
    group = db.relationship("StudyGroup", back_populates="memberships")


class StudyGroup(db.Model):
    __tablename__ = "study_group"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    course = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    admin_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    admin = db.relationship("User", back_populates="owned_groups")
    memberships = db.relationship(
        "Membership", back_populates="group", cascade="all, delete-orphan"
    )
    members = db.relationship(
        "User",
        secondary="membership",
        back_populates="groups",
        viewonly=True,
    )
    announcements = db.relationship(
        "Announcement", back_populates="group", cascade="all, delete-orphan"
    )
    meetings = db.relationship(
        "Meeting", back_populates="group", cascade="all, delete-orphan"
    )


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    # Profile fields
    display_name = db.Column(db.String(120), nullable=True)
    major = db.Column(db.String(120), nullable=True)
    graduation_year = db.Column(db.Integer, nullable=True)
    bio = db.Column(db.Text, nullable=True)
    # Settings
    theme = db.Column(db.String(32), nullable=False, default="dark")
    notifications_enabled = db.Column(db.Boolean, nullable=False, default=True)
    email_updates = db.Column(db.Boolean, nullable=False, default=True)

    memberships = db.relationship(
        "Membership", back_populates="user", cascade="all, delete-orphan"
    )
    groups = db.relationship(
        "StudyGroup",
        secondary="membership",
        back_populates="members",
        viewonly=True,
    )
    owned_groups = db.relationship("StudyGroup", back_populates="admin")

    # Password handling
    # We always create new password hashes using PBKDF2-SHA256 with a 16-byte salt.
    # This is compatible with Python 3.10/3.11 and modern Flask/Werkzeug versions.
    def set_password(self, password: str) -> None:
        """Hash and store the password using PBKDF2-SHA256 and 16-byte salt.

        Use `method="pbkdf2:sha256"` and `salt_length=16` to ensure compatibility
        and resilience against timing/format issues from other hashing algorithms.
        """
        self.password_hash = generate_password_hash(
            password, method="pbkdf2:sha256", salt_length=16
        )

    def check_password(self, password: str) -> bool:
        """Verify the provided password against the stored hash.

        If the stored hash was generated with an unsupported algorithm (for
        example `scrypt:`) Werkzeug's `check_password_hash` may raise a
        ValueError like "unsupported hash type scrypt:...". We catch that and
        return False so login fails safely; existing users with `scrypt:`
        hashes must reset their passwords (see migration notes below).
        """
        try:
            return check_password_hash(self.password_hash, password)
        except ValueError as exc:
            # Detect unsupported hash type errors (common message contains
            # "unsupported hash type") and handle them safely by returning
            # False. Do NOT attempt to downgrade Werkzeug or parse other
            # algorithm internals here.
            msg = str(exc).lower()
            if "unsupported hash type" in msg or self.password_hash.startswith("scrypt:"):
                return False
            # Re-raise unexpected ValueErrors so they can be noticed.
            raise

# Migration guidance:
# - To find users whose passwords were hashed with scrypt, run this SQL:
#     SELECT id, email FROM "user" WHERE password_hash LIKE 'scrypt:%';
# - Recommended migration path:
#   1) Identify those users and require a password reset (send reset emails),
#      or force a password change on next login.
#   2) After users reset, their password hashes will be saved using
#      PBKDF2-SHA256 (the scheme used by `set_password` above).
# - We choose to require resets because attempting to verify or convert
#   scrypt hashes without the original parameters or relying on runtime
#   support can be fragile. This approach is safe and avoids downgrading
#   Werkzeug.


class Announcement(db.Model):
    __tablename__ = "announcement"
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey("study_group.id"), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    group = db.relationship("StudyGroup", back_populates="announcements")


class Meeting(db.Model):
    __tablename__ = "meeting"
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey("study_group.id"), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    date_time = db.Column(db.DateTime, nullable=False)
    location = db.Column(db.String(255), nullable=True)

    group = db.relationship("StudyGroup", back_populates="meetings")


# Study Helper removed: the StudyHelperEntry model was used by the AI study helper
# feature. It has been intentionally removed. If you need to preserve existing
# data, keep the class and run the appropriate migrations instead of deleting it.


class Assignment(db.Model):
    __tablename__ = "assignment"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False)
    course = db.Column(db.String(120), nullable=True)
    due_at = db.Column(db.DateTime, nullable=False, index=True)
    kind = db.Column(db.String(64), nullable=True)
    priority = db.Column(db.Integer, nullable=False, default=2)
    notes = db.Column(db.Text, nullable=True)
    completed = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    user = db.relationship("User", backref="assignments")
