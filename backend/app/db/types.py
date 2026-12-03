from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import JSON

JSON_VALUE = JSONB().with_variant(JSON(), "sqlite")
