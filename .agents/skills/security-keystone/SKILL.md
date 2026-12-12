---
name: security-keystone
description: "Security ceiling and harness-parity floor. Use when editing security.py, hooks, sensitive paths, governance, computer use, or harness identity. Preserve authority boundaries and harness confinement."
---

# Security keystone

Overlay ADR: [`../../../docs/adr/0004-security-unchanged.md`](../../../docs/adr/0004-security-unchanged.md).
Do not weaken these. Read the owning specs, do not copy them here:

- [`../../../docs/system-specs/modules/security.md`](../../../docs/system-specs/modules/security.md)
- [`../../../docs/system-specs/modules/sel.md`](../../../docs/system-specs/modules/sel.md)
- [`../../../docs/system-specs/modules/governance.md`](../../../docs/system-specs/modules/governance.md)
- [`../../../docs/architecture/security-deep-dive.md`](../../../docs/architecture/security-deep-dive.md)
- [`../../../docs/system-specs/modules/computer-use.md`](../../../docs/system-specs/modules/computer-use.md)
- [`../../../docs/system-specs/modules/harness-parity.md`](../../../docs/system-specs/modules/harness-parity.md)

## Floor

- Keystone paths under the data home stay in
  `security._SENSITIVE_HOME_DIRS` (policy, profiles, admission,
  computer-use JSON), including write and extract verbs.
- Apply effective permissions at this gateway's own pre-tool boundary.
- A pre-launch composition-contract change needs an explicit compatibility decision.
- Do not move computer-use authorization into fail-open hooks or restore
  removed `computer_use.*` scopes without a product decision.
- Harness identity is positive. `is_kiro_cli` is the fail-OPEN sandbox
  waiver — do not grant it to a harness without an internal sandbox.
