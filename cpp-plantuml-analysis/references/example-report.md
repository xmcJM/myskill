# C++ Architecture Report (PlantUML)

## 1. Scope and Metrics
- Analyzed root: `/home/mochi/hcomm_a3/include`
- Detected class/struct count: **3**
- Detected function definition count: **5**
- Call graph node count: **5**

### Directory Distribution
| Directory | File Count |
|---|---:|
| `hccl` | 4 |
| `.` | 1 |

## 2. Class Diagram
```plantuml
@startuml
hide empty members
skinparam classAttributeIconSize 0
struct HcclCommConfigDef {
  - char reserved[HCCL_COMM_CONFIG_INFO_BYTES]
  - uint32_t hcclBufferSize
  - uint32_t hcclDeterministic
  - char hcclCommName[COMM_NAME_MAX_LENGTH]
  - char hcclUdi[UDI_MAX_LENGTH]
  - uint32_t hcclOpExpansionMode
}
struct HcclRootInfoDef {
  - char internal[HCCL_ROOT_INFO_BYTES]
}
struct HcclSendRecvItemDef {
  - HcclSendRecvType sendRecvType
  - void *buf
  - uint64_t count
  - HcclDataType dataType
  - uint32_t remoteRank
}
@enduml
```

### Class Inventory (Top 20)
| Class | Kind | Base Count | Member Count | Method Count | Source |
|---|---|---:|---:|---:|---|
| `HcclCommConfigDef` | struct | 0 | 6 | 0 | `hccl_types.h` |
| `HcclRootInfoDef` | struct | 0 | 1 | 0 | `hccl_types.h` |
| `HcclSendRecvItemDef` | struct | 0 | 5 | 0 | `hccl_types.h` |

## 3. Sequence Diagram
```plantuml
@startuml
autonumber
participant Global
Global -> Global : EndpointDescInit() calls memset_s()
@enduml
```

### Reconstructed Call Flow (Top 12)
1. `EndpointDescInit` -> `memset_s`

## 4. Detailed Analysis
### 4.1 Static Structure
- Inheritance edges and member-based composition edges are extracted heuristically from declarations.
- If core relationships are missing, manually add `ClassA --> ClassB` or `ClassA <|-- ClassB` lines in the PlantUML block.

### 4.2 Dynamic Behavior
- Sequence flow is reconstructed from function-body call tokens.
- The generated flow is a representative path, not runtime tracing; verify against real entry points and integration tests.

### 4.3 Coupling and Complexity Hotspots
| Node | Interaction Score |
|---|---:|
| `EndpointDescInit` | 4 |
| `memset_s` | 4 |
| `CommLinkInit` | 3 |
| `HcclChannelDescInit` | 3 |
| `HcommChannelDescInit` | 2 |
| `UNLIKELY` | 2 |
| `HcclCommConfigInit` | 0 |

- Higher interaction score typically indicates orchestration roles, high fan-out logic, or shared utility dependence.

### 4.4 Risks and Refactoring Targets
- Validate ownership boundaries for classes with dense outgoing calls.
- Split classes that combine state management and IO/service orchestration.
- Replace implicit cross-module calls with explicit interfaces where feasible.
- Add tests around the extracted sequence path before major refactors.

## 5. Assumptions and Limits
- Parsing is regex-based and does not fully expand macros, templates, or conditional compilation.
- Overloaded operators, lambda-heavy code, and generated code may be under-resolved.
- Treat this report as a baseline draft; iterate by refining both diagrams and narrative analysis.
