from .contracts import CapabilityReport, ModelCandidate, ModelSelection, RoutingTier, RunConfig, TaskSpec


def select_model(task: TaskSpec, role: str, report: CapabilityReport, config: RunConfig) -> ModelSelection:
    """Select the first approved exact pair with applicable, positive evidence."""
    if role not in config.roles:
        raise ValueError("Unknown routing role")
    if task.risk not in ("low", "medium", "high"):
        raise ValueError("Unknown task risk")
    rule: RoutingTier = "strong" if task.risk == "high" else "normal"

    def decision(reason: str, candidate: ModelCandidate | None = None) -> ModelSelection:
        return ModelSelection(
            role, rule, candidate, reason, report.cli_version,
            report.provider, report.auth_mode, config.revision_hash,
        )

    if report.failure is not None:
        return decision(report.failure)
    if not report.cli_version or (report.provider, report.auth_mode) != (config.policy.provider, config.policy.auth_mode):
        return decision("unverified-effective-cli")
    if report.config_revision_hash != config.revision_hash:
        return decision("unverified-config-revision")

    pools = config.roles[role]
    pool = pools.strong if rule == "strong" else pools.normal
    if not pool:
        return decision("empty-approved-pool")
    evidence = {(entry.model, entry.effort): entry for entry in report.candidates}
    for index, candidate in enumerate(pool):
        observed = evidence.get((candidate.model, candidate.effort))
        if observed is None or observed.status == "unverified":
            return decision("unverified-candidate")
        if observed.status == "available":
            return decision("approved-fallback" if index else "primary", observed)
    return decision("unavailable-pool")
