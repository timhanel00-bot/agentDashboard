"""The thinking level in each vendor's own stages."""

from types import SimpleNamespace as NS

from agent_dashboard.modelcatalog.catalogue import (
    CatalogueModel,
    EffortStage,
    ModelCatalogue,
    Vendor,
)
from agent_dashboard.modelcatalog.thinking import native, nearest_level, pick
from agent_dashboard.runtime.terok.session import TerokSession


def _model(model_id, *stages):
    return CatalogueModel(
        id=model_id, label=model_id, efforts=[EffortStage(id=s, label=s) for s in stages]
    )


CATALOGUE = ModelCatalogue(
    vendors=[
        Vendor(
            id="codex",
            name="Codex",
            models=[_model("astra", "low", "medium", "high", "xhigh", "max", "ultra")],
        ),
        Vendor(id="small", name="S", models=[_model("m", "low", "medium", "high")]),
        Vendor(id="opencode", name="OpenCode", models=[_model("opencode/free")]),
    ]
)


def test_levels_map_to_the_stages_each_model_offers():
    assert [native(CATALOGUE, "codex", "astra", lvl) for lvl in ("low", "xhigh", "max")] == [
        "low",
        "xhigh",
        "max",
    ]
    assert native(CATALOGUE, "small", "m", "max") == "high"  # the highest it has
    assert native(CATALOGUE, "opencode", "opencode/free", "high") is None  # no stages
    assert native(CATALOGUE, "custom", None, "high") == "high"  # unknown vendor: as it is
    # Stage names of another order: the same relative height.
    assert pick(["quick", "deep", "deeper"], "max") == "deeper"
    assert pick(["minimal", "low", "high", "default"], "medium") == "low"  # tie: the lower
    assert nearest_level("ultra") == "max" and nearest_level("minimal") == "low"


async def test_a_session_picks_the_stage_from_what_the_model_reports():
    """An OpenCode model with variants (DeepSeek's) that the catalogue does not know yet."""
    session = TerokSession(["true"], thinking="xhigh")
    session.config_options = [
        NS(id="model", type="select", category="model", current_value="deepseek/r2", options=[]),
        NS(
            id="effort",
            type="select",
            category="thought_level",
            current_value="default",
            options=[NS(value=v, name=v) for v in ("low", "high", "max", "default")],
        ),
    ]
    sent = []

    async def set_option(config_id, value):
        sent.append((config_id, value))
        return True

    session._set_option = set_option
    assert await session._fit_thinking([])
    assert sent == [("effort", "high")] and session.effort == "high"  # xhigh lies nearer high
