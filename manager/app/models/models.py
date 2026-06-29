import datetime
from sqlalchemy import (
    Integer, String, Boolean, DateTime, Text, ForeignKey, BigInteger
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base


class AdminUser(Base):
    __tablename__ = "admin_user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)


class GlobalSettings(Base):
    __tablename__ = "global_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cf_api_key: Mapped[str] = mapped_column(String(256), default="")
    check_interval_hours: Mapped[int] = mapped_column(Integer, default=6)
    default_countdown_json: Mapped[str] = mapped_column(Text, default="[900,600,300,60,30]")
    default_retention_count: Mapped[int] = mapped_column(Integer, default=5)


class Modpack(Base):
    __tablename__ = "modpacks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    cf_project_id: Mapped[int] = mapped_column(Integer, nullable=False)
    cf_slug: Mapped[str] = mapped_column(String(128), nullable=False)
    current_file_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    release_channel: Mapped[str] = mapped_column(String(16), default="release")
    memory_limit: Mapped[str] = mapped_column(String(16), default="4G")
    auto_apply: Mapped[bool] = mapped_column(Boolean, default=False)
    countdown_schedule_json: Mapped[str] = mapped_column(
        Text, default='[900,600,300,60,30]'
    )
    retention_count: Mapped[int] = mapped_column(Integer, default=5)
    java_version: Mapped[str] = mapped_column(String(16), default="java21")
    extra_env_json: Mapped[str] = mapped_column(Text, default="{}")
    # list of {"id": "1579830", "label": "Unofficial CC:Tweaked"}
    excluded_mods_json: Mapped[str] = mapped_column(Text, default="[]")
    update_available: Mapped[bool] = mapped_column(Boolean, default=False)
    latest_file_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latest_file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)

    instance: Mapped["ServerInstance | None"] = relationship(
        back_populates="modpack", uselist=False, cascade="all, delete-orphan"
    )
    backups: Mapped[list["Backup"]] = relationship(
        back_populates="modpack", cascade="all, delete-orphan"
    )
    update_history: Mapped[list["UpdateHistory"]] = relationship(
        back_populates="modpack", cascade="all, delete-orphan"
    )


class ServerInstance(Base):
    __tablename__ = "server_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    modpack_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("modpacks.id"), nullable=False
    )
    container_name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    game_port: Mapped[int] = mapped_column(Integer, nullable=False)
    rcon_port: Mapped[int] = mapped_column(Integer, nullable=False)
    rcon_password: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="stopped"
    )  # stopped/starting/running/updating/rolling_back

    modpack: Mapped["Modpack"] = relationship(back_populates="instance")


class Backup(Base):
    __tablename__ = "backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    modpack_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("modpacks.id"), nullable=False
    )
    filepath: Mapped[str] = mapped_column(Text, nullable=False)
    file_id_snapshot: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, default=datetime.datetime.utcnow
    )
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    modpack: Mapped["Modpack"] = relationship(back_populates="backups")


class UpdateHistory(Base):
    __tablename__ = "update_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    modpack_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("modpacks.id"), nullable=False
    )
    old_file_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    new_file_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="success")  # success/rolled_back/failed
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, default=datetime.datetime.utcnow
    )
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    log_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    modpack: Mapped["Modpack"] = relationship(back_populates="update_history")
