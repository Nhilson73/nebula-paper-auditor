"""Synthetic checks for the no-network judging default."""

from paper_auditor.config import AuditorSettings


def test_default_configuration_is_offline_without_environment_leakage():
    settings = AuditorSettings(_env_file=None)

    assert settings.auditor_mode == "deterministic"
    assert settings.allow_external_retrieval is False


def test_hosted_model_mode_requires_explicit_opt_in():
    settings = AuditorSettings(auditor_mode="hybrid", _env_file=None)

    assert settings.auditor_mode == "hybrid"
    assert settings.allow_external_retrieval is False
