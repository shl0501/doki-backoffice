from __future__ import annotations
from typing import TYPE_CHECKING
from sqlalchemy import BigInteger, ForeignKey, SmallInteger, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base
if TYPE_CHECKING:
    from app.models.character.character_stage import CharacterStage
class CharacterStageIntroPage(Base):
    __tablename__ = "character_stage_intro_page"
    __table_args__ = (UniqueConstraint("character_stage_id", "page_no", name="uq_stage_intro_page"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_stage_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("character_stage.id", ondelete="RESTRICT"), nullable=False)
    page_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    # 원천 이름(응답에 내려가는 주소가 아니다). 주소는 image_media_id 의 파일 키로 만든다(api-svc ADR-0032).
    image_url: Mapped[str | None] = mapped_column(Text)
    image_media_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("media.id", ondelete="SET NULL"))
    character_stage: Mapped["CharacterStage"] = relationship(back_populates="intro_pages")
