from app.core.models import AgentApiConfig, AgentId
from app.core.skills import (
    PLUGIN_REGISTRY,
    compose_system_prompt,
    get_mcps_for_agent,
    get_skills_for_agent,
)


def test_skills_and_mcps_exist_for_all_agents():
    for aid in AgentId:
        skills = get_skills_for_agent(aid)
        mcps = get_mcps_for_agent(aid)
        assert len(skills) >= 2
        assert len(mcps) >= 2
    assert len(PLUGIN_REGISTRY) >= 3


def test_compose_system_prompt_additive_vs_override():
    cfg_add = AgentApiConfig(
        system_prompt="Always respond in Vietnamese.",
        override_base_prompt=False,
        enabled_skills=["prd-template"],
        enabled_mcps=["github-mcp"],
    )
    prompt_add = compose_system_prompt(AgentId.PM, cfg_add)
    assert "Atlas" in prompt_add
    assert "PRD & Backlog Template" in prompt_add
    assert "GitHub MCP Server" in prompt_add
    assert "[User Custom Instructions]" in prompt_add
    assert "Always respond in Vietnamese." in prompt_add

    cfg_override = AgentApiConfig(
        system_prompt="Custom PM Persona Only",
        override_base_prompt=True,
        enabled_skills=["prd-template"],
    )
    prompt_ovr = compose_system_prompt(AgentId.PM, cfg_override)
    assert "Atlas" not in prompt_ovr
    assert "Custom PM Persona Only" in prompt_ovr
    assert "PRD & Backlog Template" in prompt_ovr
