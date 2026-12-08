# Worker model binding in Hermes

Reviewed December 8, 2026 at Hermes Agent `1e1de36c3cb114d0235f59b6a4043a6b748bcc1f`
and official plugins `9a69933f4fccbdbbf41dd4067f68acc25f0f8583`. These findings
describe the source revisions. Offline checks exercised the upstream default and optional
backend methods with synthetic configuration. They confirmed the declared task parameters,
explicit routes, and the empty route returned on omission with no default configured for
the optional backends. No provider or operator machine was contacted for these checks.

## HermesUltraCode

The optional `core/router.py` recommendation is written to a released dispatch's audit
record. If no candidate clears the filters it records `no_eligible_worker`. Empty model
and lab fields identify the abstention. Estimated cost and savings are zero. The release
decision comes from the gate. The legacy `RouterConfig.default_api_worker` and
`HERMESULTRACODE_DEFAULT_API_WORKER` settings remain accepted for compatibility.
They no longer provide a fallback or override eligibility. The Hermes execution route can differ
from the audit recommendation. See [gate integration](../core/gate.py) and the
[delegate hook](../adapters/hermes_hook.py).

## Upstream execution interfaces

| Interface | How Hermes selects a worker |
| --- | --- |
| Default `delegate_task` backend | The bundled backend takes its model/provider from the delegation config, with parent-route inheritance. It declares no per-task route parameters. Adding a raw `model` field to the task is unsupported. [Backend implementation][default] |
| Optional advanced-delegation plugin | Version 1.2.1 requires Hermes 0.22.5 or later. The active backend exposes a configured `option` through `model_map` or a configured `profile` through `profile_routes`. An omitted choice can select the configured default or the parent. A profile carries its own credentials and terminal policy. Check the active session's schema and resolve the named route. [Manifest][manifest] and [behavior][advanced] |
| Stock Kanban | `hermes kanban create` accepts `--model` and an optional `--provider`. `hermes kanban set-model` changes the next dispatch. At the pinned revision the owner verifies the running claim and assignee, reads the card's model and provider overrides, and builds its launch policy. Without a model override the worker normally uses the assignee's config. [CLI documentation][kanban] and [gateway implementation][gateway] |

## Requirements before connecting a route to execution

A future adapter must stop on abstention before invoking a backend that could inherit a
default. For each initial attempt and retry, check the resolved provider, endpoint and
model against the same risk tier, capability floor, local trust and liveness limits, and
full input plus output budget. The advisory gate path uses token estimates. Execution
requires a budget for the assembled request, including tools and output allowance.

Preserve reviewer independence and the gate's release decision. Check that a destination
is approved for the task data and that a profile's credentials, skills, tools and
permissions are authorized for the task. A route name or gate release alone does not grant
permission to transmit the payload, change approval settings, or perform external actions.

Hermes model routes may inherit a configured fallback chain. A profile route uses its
own profile's chain. Every reachable destination needs the same checks, or the relevant
chain must be disabled and verified. Prove the effective binding and failure behavior with
a synthetic task on the installed Hermes version before enabling any dispatch. See
[upstream route resolution][routes].

[default]: https://github.com/NousResearch/hermes-agent/blob/1e1de36c3cb114d0235f59b6a4043a6b748bcc1f/plugins/delegation/default/__init__.py#L1-L38
[manifest]: https://github.com/NousResearch/hermes-official-plugins/blob/9a69933f4fccbdbbf41dd4067f68acc25f0f8583/advanced-delegation/plugin.yaml
[advanced]: https://github.com/NousResearch/hermes-official-plugins/blob/9a69933f4fccbdbbf41dd4067f68acc25f0f8583/advanced-delegation/README.md#how-it-works
[kanban]: https://github.com/NousResearch/hermes-agent/blob/1e1de36c3cb114d0235f59b6a4043a6b748bcc1f/website/docs/user-guide/features/kanban.md#per-task-model-override
[gateway]: https://github.com/NousResearch/hermes-agent/blob/1e1de36c3cb114d0235f59b6a4043a6b748bcc1f/gateway/session_kanban.py#L21-L82
[routes]: https://github.com/NousResearch/hermes-agent/blob/1e1de36c3cb114d0235f59b6a4043a6b748bcc1f/agent/subagents/routes.py#L188-L256
