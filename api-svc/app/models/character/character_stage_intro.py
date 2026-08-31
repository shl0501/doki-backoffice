from __future__ import annotations

from typing import Optional

from sqlalchemy import BigInteger, ForeignKey, SmallInteger, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CharacterStageIntro(Base):
    """통화에 들어가기 전 넘겨 읽는 소개 한 장.

    한 단계에 여러 줄이 `page_no` 순서로 붙는다. 문구만 고치는 일이 앱 배포를
    기다리지 않게 하려고 표로 뺐다 — `character_stage.story` 는 문단 하나여서
    장마다 사진이 따로 붙는 지금 화면을 담지 못한다.
    """

    __tablename__ = "character_stage_intro"
    __table_args__ = (
        UniqueConstraint("character_id", "stage_no", "page_no", name="uq_stage_intro_page"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: 1부터. 넘기는 순서 그대로다.
    page_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    #: 제목 아래 한 줄. 없는 장이 더 많다.
    body: Mapped[Optional[str]] = mapped_column(Text)
    #: 이 장에 깔 사진. 비면 앱이 단계 사진으로 떨어진다.
    image_url: Mapped[Optional[str]] = mapped_column(Text)
