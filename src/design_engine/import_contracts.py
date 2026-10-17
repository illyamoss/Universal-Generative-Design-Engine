"""Managed precision-CAD interchange contracts."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel


class CadImportArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    data_base64: str | None = Field(default=None, min_length=1, max_length=22369624)
    source_artifact_id: str | None = Field(default=None, min_length=1)
    source_up_axis: Literal["Y", "Z"]
    component_path: list[Annotated[int, Field(ge=0, le=255)]] | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        description="Zero-based XDE occurrence path from source hierarchy; omitted imports all roots.",
    )

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.data_base64 is None) == (self.source_artifact_id is None):
            raise ValueError("Provide exactly one of data_base64 or source_artifact_id")
        return self
