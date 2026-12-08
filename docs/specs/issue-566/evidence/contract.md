---
type: evidence
workItem: "issue-566"
---

# T3 — contract: the three `checkpoint` operations

Run at commit `9d3c6042` with `THE_LOOP_INSTANCE`, `THE_LOOP_WORK_ITEM` and
`THE_LOOP_CLI_CONFIG` unset.

```sh
cd cli && env -u THE_LOOP_INSTANCE -u THE_LOOP_WORK_ITEM -u THE_LOOP_CLI_CONFIG uv run python -m pytest -q tests/test_api_contract_parity.py tests/test_sdk_docs_parity.py
```

```text
............                                                             [100%]
12 passed in 4.10s
```

Exit code 0. The twelve tests, from `pytest --collect-only -q` at the same commit:

```text
tests/test_api_contract_parity.py::test_served_schema_matches_the_authored_contract[manager]
tests/test_api_contract_parity.py::test_served_schema_matches_the_authored_contract[worker]
tests/test_api_contract_parity.py::test_the_comment_body_carries_the_summary_as_the_contract_says
tests/test_api_contract_parity.py::test_both_roles_serve_one_mcp_tool_list
tests/test_api_contract_parity.py::test_the_router_carries_exactly_the_apps_operations
tests/test_api_contract_parity.py::test_gateway_served_schema_matches_the_authored_contract
tests/test_api_contract_parity.py::test_stored_envelopes_match_the_contracts_envelope_schema
tests/test_api_contract_parity.py::test_a_manager_answers_every_operation_the_routes_call
tests/test_sdk_docs_parity.py::test_p1_every_public_symbol_is_documented
tests/test_sdk_docs_parity.py::test_p2_every_namespace_method_reaches_core
tests/test_sdk_docs_parity.py::test_p3_every_required_binary_is_documented
tests/test_sdk_docs_parity.py::test_p4_the_documented_table_names_no_binary_that_is_gone
```

What this holds the change to (R10.6, R10.9):

- The authored contract `docs/api-specs/openapi/the-loop.v1.yaml` carries the operations
  `checkpointSave`, `checkpointResume` and `checkpointShow`. The schema the service
  serves matches that file as a worker and as a manager, so an operation in one and
  not in the other fails `test_served_schema_matches_the_authored_contract`.
- A manager answers every operation the routes call, the three new ones included.
- The SDK parity test lists the `checkpoint` namespace (`the_loop.core.checkpoint`):
  its public symbols are documented and each method reaches core.
