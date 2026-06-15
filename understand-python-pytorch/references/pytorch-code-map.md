# PyTorch Code Map

Use this reference only when a task needs PyTorch implementation tracing.

## Common Layers

```text
Python public API
  -> Python wrapper / module / nn class
  -> torch._C / _VF / torch.ops / dispatcher
  -> schema in native_functions.yaml or explicit TORCH_LIBRARY registration
  -> C++ kernel, composite implementation, autograd formula, or backend override
  -> device/runtime library when using CUDA, XPU, NPU, HCCL, NCCL, etc.
```

## Files And Directories

- `torch/`: Python frontend APIs, modules, wrappers, monkey patches, and package exports.
- `torch/nn/`: module classes and functional wrappers.
- `torch/distributed/distributed_c10d.py`: Python distributed entry points and process-group management.
- `torch/csrc/distributed/c10d/`: C++ c10d stores, process groups, work handles, and distributed bindings.
- `aten/src/ATen/native/native_functions.yaml`: operator schemas and dispatch declarations.
- `aten/src/ATen/native/`: many CPU/composite/native C++ kernels.
- `torch/csrc/autograd/`: autograd engine and C++ autograd integration.
- `tools/autograd/`: generation inputs and scripts for generated autograd code.
- `c10/`: core utilities, dispatcher, device, scalar, stream, and registry primitives.
- `test/`: behavior contracts; prefer tests matching the API before broad implementation reading.

## Python To Dispatcher Clues

- `_VF.foo`: VariableFunctions binding, usually generated and backed by ATen ops.
- `torch._C._nn.foo`: C++ extension binding for selected NN functions.
- `torch.ops.aten.foo`: direct dispatcher operator call.
- `torch.library.Library`: Python-side operator registration or override.
- `OpOverload` / `OpOverloadPacket`: dispatcher-facing Python operator handles.

When one of these appears, search by operator name in:

```bash
rg -n "foo\\(" torch aten test
rg -n "foo" aten/src/ATen/native/native_functions.yaml
rg -n "TORCH_LIBRARY.*foo|m\\.def\\(.*foo|TORCH_LIBRARY_IMPL" aten torch c10
```

## Dispatcher Checklist

When explaining a dispatched op, identify:

- Schema name, overload name, and input/output signature.
- Dispatch key path when visible: CPU, CUDA, CompositeImplicitAutograd, Autograd, PrivateUse1, etc.
- Python wrapper behavior before dispatch: dtype/device checks, shape normalization, kwargs defaults.
- Kernel or composite implementation.
- Whether backward is automatic, generated, composite, or custom.

## Distributed And ProcessGroup

`c10d` is PyTorch's distributed communication layer. A `ProcessGroup` represents a group of ranks and exposes collective/P2P methods. Concrete backends implement those methods:

```text
ProcessGroup / Backend
  -> ProcessGroupGloo
  -> ProcessGroupNCCL
  -> ProcessGroupMPI
  -> extension backends, e.g. ProcessGroupHCCL
```

Trace distributed calls in this order:

1. Python API in `torch.distributed.distributed_c10d`.
2. Default group or explicit group resolution.
3. Backend selection for the tensor device.
4. Concrete process group method.
5. Backend library call such as NCCL/HCCL/Gloo.

For non-trivial distributed explanations, separate:

- Initialization path: import side effects, backend registration, process-group creation, backend binding.
- Execution path: user collective call, backend lookup, concrete `ProcessGroup*` method, communicator lookup/creation, runtime library call, returned `Work`.

Search terms:

```bash
rg -n "init_process_group|new_group|_new_process_group_helper|_get_backend|_register_backend" torch torch_npu
rg -n "Backend.register_backend|ProcessGroup[A-Za-z]+|Work[A-Za-z]*" torch torch_npu
```

## torch_npu Pattern

For Ascend NPU code, look for:

- `torch_npu/__init__.py`: import-time initialization.
- `torch_npu/_init/core/module_loader.py`: creates `torch_npu._C._distributed_c10d`.
- `torch_npu/_init/registry/backend.py`: renames `PrivateUse1` to `npu` and registers `torch.npu`.
- `torch_npu/_init/registry/distributed.py`: registers `hccl` and `lccl` with `Backend.register_backend`.
- `torch_npu/_init/registry/registry_manager.py`: orders NPU, distributed, dynamo, RPC, and inductor registration.
- `torch_npu/_init/patches/distributed_patches.py`: patches selected `torch.distributed` functions.
- `torch_npu/_C._distributed_c10d`: C++ distributed extension module.
- `torch_npu/distributed/distributed_c10d.py`: patched process-group helper and NPU-specific distributed API wrappers.
- `torch_npu/csrc/distributed/Init.cpp`: pybind exposure for `ProcessGroupHCCL`, `ProcessGroupLCCL`, and methods exposed to Python.
- `torch_npu/csrc/distributed/ProcessGroupHCCL.*`: HCCL c10d backend.
- `torch_npu/csrc/distributed/HCCLUtils.*`: HCCL dtype mapping, `HCCLComm` RAII wrapper, communicator init/destroy/error checks.
- `torch_npu/csrc/distributed/HcclOps.cpp`: custom dispatcher wrappers for selected HCCL ops.
- `torch_npu/csrc/core/npu/interface/*Interface.*`: dynamic loading wrappers for CANN/HCCL symbols.
- `torch_npu/csrc/core/npu/register/FunctionLoader.*`: `dlopen`/`dlsym` based dynamic symbol loading.
- `PrivateUse1`: PyTorch extension device hook used by out-of-tree backends.

Typical distributed path:

```text
torch_npu import
  -> register "npu" as PrivateUse1 device
  -> register "hccl" backend for device ["npu"]
  -> dist.init_process_group("hccl")
  -> ProcessGroupHCCL
  -> HCCL communicator creation
  -> hcclAllReduce / hcclBroadcast / hcclSend / hcclRecv
```

Concrete HCCL initialization checkpoints:

```text
torch_npu/__init__.py::_initialize
  -> module_loader.py::_initialize_c_extension_children
  -> registry_manager.py::_register_components
  -> backend.py::register_privateuse1_backend
  -> distributed.py::register_distributed_backend_for_npu
  -> distributed_c10d.py::_patched_new_process_group_helper
  -> Init.cpp pybind ProcessGroupHCCL
  -> ProcessGroupHCCL.cpp::ProcessGroupHCCL
```

Concrete HCCL operation checkpoints:

```text
torch.distributed collective
  -> ProcessGroup._get_backend(torch.device("npu"))
  -> ProcessGroupHCCL.cpp::allreduce / broadcast / send / recv
  -> ProcessGroupHCCL.cpp::collective
  -> ProcessGroupHCCL.cpp::getHCCLComm
  -> ProcessGroupHCCL.cpp::broadcastMasterID
  -> HCCLUtils.cpp::HCCLComm::create_config
  -> hcclCommInitRootInfoConfig
  -> hcclAllReduce / hcclBroadcast / hcclSend / hcclRecv
```

PlantUML template for PTA/HCCL:

```plantuml
@startuml
actor User
participant "torch_npu/__init__.py" as InitPy
participant "_init/registry/distributed.py" as RegDist
participant "torch.distributed\nc10d helper" as C10d
participant "csrc/distributed/Init.cpp" as Bind
participant "ProcessGroupHCCL.cpp" as PG
participant "HCCLUtils.cpp\nHCCLComm" as Comm
participant "libhccl.so" as HCCL

User -> InitPy: import torch_npu
InitPy -> RegDist: register_distributed_backend_for_npu()
RegDist -> C10d: Backend.register_backend("hccl", devices=["npu"])
User -> C10d: init_process_group("hccl")
C10d -> Bind: create ProcessGroupHCCL(...)
Bind -> PG: ProcessGroupHCCL(store, rank, size, options)
User -> C10d: all_reduce(tensor)
C10d -> PG: allreduce(tensors, opts)
PG -> PG: collective(...)
group lazy communicator creation
  PG -> PG: getHCCLComm(...)
  PG -> HCCL: hcclGetRootInfo(...)
  PG -> C10d: Store.set/get(root info)
  PG -> Comm: HCCLComm::create_config(...)
  Comm -> HCCL: hcclCommInitRootInfoConfig(...)
end
PG -> HCCL: hcclAllReduce(...)
PG --> C10d: WorkHCCL
C10d --> User: Work / wait()
@enduml
```

## Explanation Standards

Prefer a narrow, evidence-backed answer:

- Show the call chain with exact file links.
- Include a source evidence table before the prose for medium/deep answers.
- Include a PlantUML sequence diagram for multi-hop flows.
- Quote code only when short and necessary.
- Explain why each transition happens.
- Separate "this code proves" from "this likely means".
- If a symbol is generated or loaded dynamically, identify the generation/load mechanism and stop at the visible boundary.
