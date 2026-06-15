---
name: understand-python-pytorch
description: Analyze and explain Python code with emphasis on PyTorch internals, concrete source files, and call-sequence diagrams. Use when Codex needs to help a user understand Python source, trace a PyTorch API or module implementation, follow calls across torch Python, torch._C bindings, dispatcher/operator schemas, autograd, distributed c10d, torch_npu/privateuse backends, or explain how a user-facing PyTorch behavior is implemented in the repository. Prefer exact file/function/line evidence and include PlantUML sequence diagrams for non-trivial call flows.
---

# Understand Python PyTorch

## Core Workflow

Start from the exact user-facing symbol, file, or behavior. Prefer source-grounded explanation over memory.

1. Identify the entry point:
   - For an API, locate the exported Python symbol with `rg`.
   - For a method, inspect class inheritance, monkey patches, and imports.
   - For a behavior, find tests first, then implementation.
2. Trace the call boundary:
   - Stay in Python while the code is Python.
   - When reaching `torch._C`, `_VF`, `torch.ops`, `OpOverload`, or generated bindings, switch to the dispatcher/operator path.
   - When reaching distributed APIs, inspect `torch.distributed.distributed_c10d`, `ProcessGroup`, and backend registration.
3. Read the smallest complete slice:
   - Entry API, validation/wrapping, dispatcher binding, backend implementation, and relevant tests.
   - Avoid unrelated refactors or full-directory summaries unless asked.
4. Explain using concrete call chains:
   - Include file references and function/class names.
   - Include a source evidence table for medium/deep explanations.
   - Include a PlantUML sequence diagram for multi-hop flows unless the user asks for prose only.
   - Distinguish observed code facts from inference.
   - Mention missing source or generated-code boundaries when exact implementation is not present.

## Repository Search Rules

Use `rg` and `rg --files` first. Search in parallel when reading independent files.

Useful patterns:

```bash
rg -n "def api_name|class ClassName|api_name\\(" torch test
rg -n "TORCH_LIBRARY|TORCH_LIBRARY_IMPL|m\\.def|native_functions.yaml|DispatchKey|REGISTER" aten torch c10
rg -n "Backend.register_backend|ProcessGroup|_new_process_group_helper|_register_backend" torch torch_npu
rg -n "torch\\.ops|_C\\.|_VF\\.|OpOverload|Library\\(" torch
```

When analyzing PyTorch or a PyTorch extension, also read `references/pytorch-code-map.md` if any of these appear: dispatcher, `native_functions.yaml`, `torch._C`, autograd, c10d, ProcessGroup, backend registration, PrivateUse1, torch_npu.

## Source Evidence Requirements

For implementation explanations, first build a compact evidence table before writing conclusions:

```text
文件 | 符号/函数 | 作用 | 关键行
path.py | function_name | registers backend | line
path.cpp | Class::method | calls runtime API | line
```

Rules:

- Prefer exact local file links with line numbers in the final answer.
- Name the function, class, macro, or registration site that proves each transition.
- If the repository lacks the upstream PyTorch file, state the missing boundary and continue with visible PTA/extension code.
- Do not cite a file unless it was read or matched by a targeted search.

## Sequence Diagram Requirements

For any flow with at least 4 meaningful hops, include a PlantUML sequence diagram. Keep it source-grounded and name participants after concrete layers or files.

Use this shape:

```plantuml
@startuml
actor User
participant "Python API\nfile.py" as Py
participant "c10d helper\nfile.py" as C10d
participant "C++ binding\nInit.cpp" as Bind
participant "Backend\nProcessGroupX.cpp" as PG
participant "Runtime library\nlibxxx.so" as Rt

User -> Py: public_api(...)
Py -> C10d: helper(...)
C10d -> Bind: create backend
Bind -> PG: Class(...)
PG -> Rt: runtimeCall(...)
Rt --> PG: status
PG --> User: Work/result
@enduml
```

Diagram rules:

- Use `group`, `alt`, and `opt` for lazy initialization, cached paths, backend branches, and error handling.
- Put exact function names on arrows, not vague labels.
- Add a short note when the flow crosses into generated code, dynamic loading, or an external library.
- Keep one main diagram unless the user asks for multiple diagrams or the flow has separate initialization and execution phases.

## Python Code Reading

Track these before explaining behavior:

- Imports and aliases that replace the apparent implementation.
- Decorators, wrappers, context managers, and monkey patches.
- Dynamic registration through registries, dispatch tables, or module import side effects.
- Type-dependent branches, device-dependent branches, and feature flags.
- Tests that encode the expected public contract.

If the Python function mostly forwards into C++ or generated code, say so clearly and continue through the binding instead of stopping at the wrapper.

## PyTorch-Specific Trace Points

For tensor operations:

- Find Python API wrapper in `torch/`, `torch/_refs/`, `torch/nn/`, or `torch/functional.py`.
- Check whether it calls `_C._nn`, `_VF`, `torch.ops.aten.*`, or a Python reference implementation.
- Search `aten/src/ATen/native/native_functions.yaml` for schema and dispatch mapping.
- Search C++ implementation by function name, schema name, or kernel registration.

For autograd:

- Identify whether backward is generated from derivatives metadata, implemented as a custom autograd Function, or handled by composite decomposition.
- Search `tools/autograd`, `derivatives.yaml`, and generated references only as needed.

For distributed:

- Start at `torch.distributed.distributed_c10d`.
- Identify the `ProcessGroup` and concrete backend.
- Trace backend registration and `_register_backend`.
- Then inspect backend methods such as `allreduce`, `broadcast`, `send`, `recv`, and returned `Work`.
- For medium/deep answers, split the explanation into initialization path and operation execution path.

For torch_npu/private backends:

- Check import-time registration and patches first.
- Search for `PrivateUse1`, `Backend.register_backend`, `torch_npu._C`, and backend-specific `ProcessGroup` classes.
- Explain both the PyTorch integration point and the vendor/backend API call.
- For HCCL, identify the specific communicator creation API and collective API, such as `hcclGetRootInfo`, `hcclCommInitRootInfoConfig`, `hcclAllReduce`, `hcclBroadcast`, `hcclSend`, or `hcclRecv`.

## Output Shape

For concise answers, use:

```text
结论:
证据:
调用链:
关键实现:
时序图:
需要注意:
```

For deeper implementation explanations, include:

- Entry API and why it resolves there.
- Source evidence table with exact files and symbols.
- Step-by-step call chain.
- Key data structures and control branches.
- Backend or dispatcher boundary.
- PlantUML sequence diagram for the main flow.
- Tests or usage examples that validate the behavior.
- File links with exact line references when available.

Do not present guesses as facts. If generated code, build artifacts, or external libraries are required and not present, state the boundary and explain the closest visible source.
