from pydantic import BaseModel, ConfigDict


class DomainModel(BaseModel):
    """Base for models sent to the frontend.

    Fields with defaults are still marked required in the response schema, so the generated
    TypeScript types do not make every defaulted field optional.
    """

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
