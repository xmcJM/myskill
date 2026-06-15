# myskill

Personal Codex skills for code analysis, interface documentation, PyTorch source tracing, and document/code consistency review.

## Included Skills

| Skill | Purpose |
| --- | --- |
| `cpp-plantuml-analysis` | Analyze C/C++ code and generate Chinese Markdown reports with PlantUML class and sequence diagrams. |
| `generate-interface-docs` | Generate structured C/C++ interface documentation from headers, source files, and call paths. |
| `understand-python-pytorch` | Explain Python/PyTorch implementation flows with source-grounded evidence and sequence diagrams. |
| `verify-docs-against-code` | Compare existing documentation against code and report missing, outdated, or incorrect descriptions. |

## Install On Another Computer

Clone this repository:

```bash
git clone https://github.com/xmcJM/myskill.git ~/myskill
```

Create the Codex skills directory:

```bash
mkdir -p ~/.codex/skills
```

Install all skills with symbolic links:

```bash
ln -sfn ~/myskill/cpp-plantuml-analysis ~/.codex/skills/cpp-plantuml-analysis
ln -sfn ~/myskill/generate-interface-docs ~/.codex/skills/generate-interface-docs
ln -sfn ~/myskill/understand-python-pytorch ~/.codex/skills/understand-python-pytorch
ln -sfn ~/myskill/verify-docs-against-code ~/.codex/skills/verify-docs-against-code
```

Restart Codex after installing. Codex discovers skills from:

```text
~/.codex/skills/<skill-name>/SKILL.md
```

## Update Existing Installation

Pull the latest skill definitions:

```bash
cd ~/myskill
git pull
```

If you installed with symbolic links, no extra copy step is needed. Restart Codex if the skills are already loaded in a running session.

## Copy Instead Of Linking

If symbolic links are not suitable, copy the directories instead:

```bash
mkdir -p ~/.codex/skills
cp -a ~/myskill/cpp-plantuml-analysis ~/.codex/skills/
cp -a ~/myskill/generate-interface-docs ~/.codex/skills/
cp -a ~/myskill/understand-python-pytorch ~/.codex/skills/
cp -a ~/myskill/verify-docs-against-code ~/.codex/skills/
```

When using copy mode, repeat the copy commands after every `git pull`.

## Notes

- Do not commit `~/.codex/auth.json` or other account credentials.
- Keep each skill directory self-contained, including its `SKILL.md`, `scripts/`, `agents/`, `references/`, and other required files.
- System skills under `~/.codex/skills/.system` are not included here.
