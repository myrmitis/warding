# Harness parity

Executable contracts live in [backend types and capability sets](../../../src/warding/acp/types.py),
[runtime selection](../../../src/warding/acp/runtimes.py),
[provider construction](../../../src/warding/config/loader.py),
[parity regression tests](../../../test/test_harness_parity.py), and the
[positive-identity gate](../../../scripts/check_harness_parity.py).
The invariant IDs are preserved in those tests and source comments.

## Review decisions

An added harness must adapt to the established seams. Changing another harness's
transport, authority, defaults or failure modes requires a separate design decision.
Require evidence before adding a harness to a capability or sandbox membership set.

**H13:** Add harness support at the `ProviderRegistry` seam without a contract-version
bump, new required argument or new failure mode on the existing Kiro path.

**H14:** Declare provider capabilities on `LLMProvider` with safe defaults. Do not
substitute a `hasattr`/`getattr` probe that silently treats an undeclared capability
as absent. [The ABC](../../../src/warding/providers/base.py) owns the interface.

Do not weaken a failing invariant to admit an adapter. If the adapter needs a
boundary change, record that decision explicitly before it lands.
