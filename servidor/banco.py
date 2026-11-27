"""Modelos e sessão do banco. PostgreSQL em produção; SQLite quando EXTRATOR_DB_URL não está definida."""
import os
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, LargeBinary, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

URL = os.environ.get("EXTRATOR_DB_URL") or "sqlite:///extrator.db"
engine = create_engine(URL)
Sessao = sessionmaker(engine, expire_on_commit=False)


def agora() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(80), unique=True)
    senha_hash: Mapped[str] = mapped_column(String(200))
    escopos: Mapped[str] = mapped_column(String(100), default="editais:ler")  # separados por espaço


class Edital(Base):
    __tablename__ = "editais"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)  # idempotência: mesmo PDF, mesmo registro
    nome_arquivo: Mapped[str] = mapped_column(String(255))
    pdf: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # só o worker carrega
    estado: Mapped[str] = mapped_column(String(20), default="na_fila")  # na_fila | processando | ok | erro
    erro: Mapped[str | None] = mapped_column(Text)
    uf: Mapped[str | None] = mapped_column(String(2), index=True)
    dados: Mapped[dict | None] = mapped_column(JSON)
    tokens_entrada: Mapped[int | None]
    tokens_saida: Mapped[int | None]
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)

    cargos: Mapped[list["Cargo"]] = relationship(cascade="all, delete-orphan")


class Cargo(Base):
    __tablename__ = "cargos"

    id: Mapped[int] = mapped_column(primary_key=True)
    edital_id: Mapped[int] = mapped_column(ForeignKey("editais.id"), index=True)
    nome: Mapped[str] = mapped_column(String(300))
    vagas: Mapped[int | None]
    salario: Mapped[float | None] = mapped_column(Float)
