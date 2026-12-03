from sqlalchemy import MetaData, String, TypeDecorator
from sqlalchemy.orm import declarative_base


class LowerCaseString(TypeDecorator):
    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, str):
            return value.lower()
        return value


Base = declarative_base(metadata=MetaData())
