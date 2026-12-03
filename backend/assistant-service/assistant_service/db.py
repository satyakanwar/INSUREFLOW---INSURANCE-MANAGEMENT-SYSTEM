from sqlalchemy.orm import DeclarativeBase

from insureflow_common.db import make_infra_tables


class Base(DeclarativeBase):
    pass


OutboxEvent, ProcessedEvent, NumberSequence = make_infra_tables(Base)
INFRA = (OutboxEvent, ProcessedEvent, NumberSequence)
