"""SQLite models and persistence helpers for chats and indexed documents."""

import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    create_engine,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


load_dotenv()

DATA_DIR = Path(os.getenv("AGENTIC_CHATBOT_DATA_DIR", "data")).expanduser().resolve()
DATABASE_PATH = DATA_DIR / "chatbot.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    f"sqlite:///{DATABASE_PATH}",
    connect_args={"check_same_thread": False},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    visitor_id: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(80), default="New chat")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        index=True,
    )

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
    )
    images: Mapped[list["ChatImage"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
    )
    documents: Mapped[list["DocumentFile"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id"),
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        index=True,
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    images: Mapped[list["ChatImage"]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
    )


class ChatImage(Base):
    __tablename__ = "chat_images"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id"),
        index=True,
    )
    message_id: Mapped[int] = mapped_column(
        ForeignKey("chat_messages.id"),
        index=True,
    )
    prompt: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(String(32))
    data: Mapped[bytes] = mapped_column(LargeBinary)

    conversation: Mapped[Conversation] = relationship(back_populates="images")
    message: Mapped[ChatMessage] = relationship(back_populates="images")


class DocumentFile(Base):
    __tablename__ = "document_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id"),
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255))
    content_hash: Mapped[str] = mapped_column(String(64))
    chunk_count: Mapped[int] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
    )

    conversation: Mapped[Conversation] = relationship(back_populates="documents")
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("document_files.id"),
        index=True,
    )
    conversation_id: Mapped[str] = mapped_column(String(36), index=True)
    content: Mapped[str] = mapped_column(Text)

    document: Mapped[DocumentFile] = relationship(back_populates="chunks")


def init_db() -> None:
    """Create the SQLite tables when the server starts for the first time."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks_fts "
                "USING fts5(content, content='document_chunks', "
                "content_rowid='id', tokenize='unicode61')"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS document_chunks_ai "
                "AFTER INSERT ON document_chunks BEGIN "
                "INSERT INTO document_chunks_fts(rowid, content) "
                "VALUES (new.id, new.content); END"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS document_chunks_ad "
                "AFTER DELETE ON document_chunks BEGIN "
                "INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content) "
                "VALUES ('delete', old.id, old.content); END"
            )
        )


def get_or_create_empty_conversation(visitor_id: str) -> tuple[Conversation, bool]:
    """Reuse this visitor's newest empty chat, or create one when none exists."""
    with SessionLocal() as db:
        conversation = (
            db.query(Conversation)
            .filter(
                Conversation.visitor_id == visitor_id,
                ~Conversation.messages.any(),
                ~Conversation.documents.any(),
            )
            .order_by(Conversation.updated_at.desc())
            .first()
        )
        if conversation is not None:
            return conversation, False

        conversation = Conversation(id=str(uuid4()), visitor_id=visitor_id)
        db.add(conversation)
        db.commit()

    return conversation, True


def get_conversation(visitor_id: str, conversation_id: str) -> Conversation | None:
    """Return a conversation only when it belongs to the current visitor."""
    with SessionLocal() as db:
        conversation = db.get(Conversation, conversation_id)

    if conversation and conversation.visitor_id == visitor_id:
        return conversation

    return None


def delete_conversation(visitor_id: str, conversation_id: str) -> bool:
    """Delete a visitor-owned conversation and its messages."""
    with SessionLocal() as db:
        conversation = (
            db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.visitor_id == visitor_id,
            )
            .first()
        )
        if conversation is None:
            return False

        db.query(ChatImage).filter(
            ChatImage.conversation_id == conversation_id
        ).delete(synchronize_session=False)
        db.query(DocumentChunk).filter(
            DocumentChunk.conversation_id == conversation_id
        ).delete(synchronize_session=False)
        db.query(DocumentFile).filter(
            DocumentFile.conversation_id == conversation_id
        ).delete(synchronize_session=False)
        db.delete(conversation)
        db.commit()

    return True


def list_conversations(visitor_id: str) -> list[Conversation]:
    """Return the current visitor's chats, most recently updated first."""
    with SessionLocal() as db:
        return list(
            db.query(Conversation)
            .filter(Conversation.visitor_id == visitor_id)
            .order_by(Conversation.updated_at.desc())
        )


def list_messages(
    conversation_id: str,
    limit: int | None = None,
) -> list[ChatMessage]:
    """Return messages oldest first; optionally keep only the newest N."""
    with SessionLocal() as db:
        query = db.query(ChatMessage).filter(
            ChatMessage.conversation_id == conversation_id
        )

        if limit is None:
            return list(query.order_by(ChatMessage.id).all())

        newest_first = query.order_by(ChatMessage.id.desc()).limit(limit).all()
        return list(reversed(newest_first))


def add_message(
    conversation_id: str,
    role: str,
    content: str,
) -> ChatMessage:
    """Save one message and update the conversation title and timestamp."""
    with SessionLocal() as db:
        conversation = db.get(Conversation, conversation_id)
        if conversation is None:
            raise LookupError("Conversation not found")

        if conversation.title == "New chat" and role == "user":
            clean_title = content.strip().replace("\n", " ")
            conversation.title = clean_title[:60] or "New chat"

        conversation.updated_at = utc_now()

        message = ChatMessage(
            conversation_id=conversation_id,
            role=role,
            content=content,
        )
        db.add(message)
        db.commit()

    return message


def add_assistant_message(
    conversation_id: str,
    content: str,
    images: list[tuple[str, bytes, str]],
) -> tuple[ChatMessage, list[ChatImage]]:
    """Persist an assistant response and its images atomically in SQLite."""
    with SessionLocal() as db:
        conversation = db.get(Conversation, conversation_id)
        if conversation is None:
            raise LookupError("Conversation not found")

        conversation.updated_at = utc_now()
        message = ChatMessage(
            conversation_id=conversation_id,
            role="assistant",
            content=content,
        )
        db.add(message)
        db.flush()

        stored_images = [
            ChatImage(
                conversation_id=conversation_id,
                message_id=message.id,
                prompt=prompt,
                mime_type=mime_type,
                data=data,
            )
            for prompt, data, mime_type in images
        ]
        db.add_all(stored_images)
        db.commit()
        db.refresh(message)

    return message, stored_images


def list_message_images(conversation_id: str) -> dict[int, list[dict[str, str]]]:
    """Return generated images grouped by message for a conversation."""
    with SessionLocal() as db:
        rows = (
            db.query(ChatImage.id, ChatImage.message_id, ChatImage.prompt)
            .filter(ChatImage.conversation_id == conversation_id)
            .order_by(ChatImage.message_id, ChatImage.id)
            .all()
        )
        images_by_message: dict[int, list[dict[str, str]]] = {}
        for image_id, message_id, prompt in rows:
            images_by_message.setdefault(message_id, []).append(
                {"id": image_id, "prompt": prompt}
            )
        return images_by_message


def get_chat_image(conversation_id: str, image_id: str) -> ChatImage | None:
    """Return an image only when it belongs to the requested conversation."""
    with SessionLocal() as db:
        return (
            db.query(ChatImage)
            .filter(
                ChatImage.id == image_id,
                ChatImage.conversation_id == conversation_id,
            )
            .first()
        )


def edit_user_message_and_truncate(
    conversation_id: str,
    message_id: int,
    content: str,
) -> ChatMessage | None:
    """Replace a user message and remove all later messages atomically."""
    with SessionLocal() as db:
        message = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.id == message_id,
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.role == "user",
            )
            .first()
        )
        if message is None:
            return None

        first_user_message = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.role == "user",
            )
            .order_by(ChatMessage.id)
            .first()
        )
        message.content = content
        if first_user_message and first_user_message.id == message.id:
            message.conversation.title = content.replace("\n", " ")[:60] or "New chat"

        later_message_ids = db.query(ChatMessage.id).filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.id > message_id,
        )
        db.query(ChatImage).filter(
            ChatImage.message_id.in_(later_message_ids)
        ).delete(synchronize_session=False)
        db.query(ChatMessage).filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.id > message_id,
        ).delete(synchronize_session=False)
        message.conversation.updated_at = utc_now()
        db.commit()
        db.refresh(message)

    return message


def truncate_assistant_message(
    conversation_id: str,
    message_id: int,
) -> bool:
    """Remove an assistant reply and later messages if it follows a user message."""
    with SessionLocal() as db:
        message = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.id == message_id,
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.role == "assistant",
            )
            .first()
        )
        if message is None:
            return False

        previous_message = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.id < message_id,
            )
            .order_by(ChatMessage.id.desc())
            .first()
        )
        if previous_message is None or previous_message.role != "user":
            return False

        removed_message_ids = db.query(ChatMessage.id).filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.id >= message_id,
        )
        db.query(ChatImage).filter(
            ChatImage.message_id.in_(removed_message_ids)
        ).delete(synchronize_session=False)
        db.query(ChatMessage).filter(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.id >= message_id,
        ).delete(synchronize_session=False)
        conversation = db.get(Conversation, conversation_id)
        if conversation is None:
            return False
        conversation.updated_at = utc_now()
        db.commit()

    return True
